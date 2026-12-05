#!/usr/bin/env python3
"""Сборка APK «Котопад» без Android SDK.

Генерирует бинарный AndroidManifest.xml (AXML), resources.arsc (одна иконка),
classes.dex (Activity с полноэкранным WebView) и упаковывает их вместе с игрой
(../index.html и ../fonts/) в android/dist/kotopad-unsigned.apk.
Подпись — штатный jarsigner из JDK (схема v1, поэтому targetSdk 28): см. build.sh.

Версия берётся из переменных окружения APK_VERSION_NAME и APK_VERSION_CODE.
"""
import struct, zlib, hashlib, zipfile, os, sys

PKG = 'com.fedotov.kotopad'
LABEL = 'Котопад'
VERSION_CODE = int(os.environ.get('APK_VERSION_CODE', '2'))
VERSION_NAME = os.environ.get('APK_VERSION_NAME', '1.1')
MIN_SDK, TARGET_SDK = 24, 28
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def pad4(b):
    return b + b'\0' * ((4 - len(b) % 4) % 4)


# ---------------------------------------------------------------- string pool (UTF-16)
def string_pool(strings):
    data = b''
    offs = []
    for s in strings:
        offs.append(len(data))
        u = s.encode('utf-16-le')
        n = len(u) // 2
        assert n < 0x8000
        data += struct.pack('<H', n) + u + b'\0\0'
    data = pad4(data)
    hdr = 28
    strings_start = hdr + 4 * len(strings)
    body = b''.join(struct.pack('<I', o) for o in offs) + data
    size = hdr + len(body)
    return struct.pack('<HHIIIIII', 0x0001, hdr, size, len(strings), 0, 0, strings_start, 0) + body


# ---------------------------------------------------------------- AndroidManifest.xml
ANDROID_NS = 'http://schemas.android.com/apk/res/android'
ATTR_IDS = {  # android:* attribute resource ids
    'label': 0x01010001, 'icon': 0x01010002, 'name': 0x01010003, 'exported': 0x01010010,
    'screenOrientation': 0x0101001e, 'configChanges': 0x0101001f,
    'minSdkVersion': 0x0101020c, 'versionCode': 0x0101021b, 'versionName': 0x0101021c,
    'targetSdkVersion': 0x01010270, 'hardwareAccelerated': 0x010102d3,
}
T_REF, T_STR, T_DEC, T_HEX, T_BOOL = 0x01, 0x03, 0x10, 0x11, 0x12


def build_manifest(icon_res_id):
    # (tag, [(ns?, name, type, value)], children)
    A = lambda n, t, v: (True, n, t, v)
    tree = ('manifest', [A('versionCode', T_DEC, VERSION_CODE), A('versionName', T_STR, VERSION_NAME),
                         (False, 'package', T_STR, PKG)], [
        ('uses-sdk', [A('minSdkVersion', T_DEC, MIN_SDK), A('targetSdkVersion', T_DEC, TARGET_SDK)], []),
        ('application', [A('label', T_STR, LABEL), A('icon', T_REF, icon_res_id),
                         A('hardwareAccelerated', T_BOOL, True)], [
            ('activity', [A('label', T_STR, LABEL), A('name', T_STR, PKG + '.MainActivity'),
                          A('exported', T_BOOL, True), A('screenOrientation', T_DEC, 1),
                          A('configChanges', T_HEX, 0x4a0)], [
                ('intent-filter', [], [
                    ('action', [A('name', T_STR, 'android.intent.action.MAIN')], []),
                    ('category', [A('name', T_STR, 'android.intent.category.LAUNCHER')], []),
                ])])])])
    # attribute-name strings first (resource map order), then everything else
    attr_names = sorted({a[1] for a in walk_attrs(tree) if a[0]}, key=lambda n: ATTR_IDS[n])
    strings = list(attr_names)

    def si(s):
        if s not in strings:
            strings.append(s)
        return strings.index(s)

    si('android'); si(ANDROID_NS)
    for a in walk_attrs(tree):
        si(a[1])
        if a[2] == T_STR:
            si(a[3])
    for tag in walk_tags(tree):
        si(tag)

    nodes = b''
    line = [1]

    def node(typ, ext):
        h = struct.pack('<HHIII', typ, 16, 16 + len(ext), line[0], 0xffffffff)
        line[0] += 1
        return h + ext

    ns_ext = struct.pack('<II', si('android'), si(ANDROID_NS))
    nodes += node(0x0100, ns_ext)

    def emit(el):
        nonlocal nodes
        tag, attrs, kids = el
        attrs = sorted(attrs, key=lambda a: (ATTR_IDS.get(a[1], 0xffffffff) if a[0] else 0xfffffffe))
        ab = b''
        for is_ns, name, typ, val in attrs:
            ns = si(ANDROID_NS) if is_ns else 0xffffffff
            if typ == T_STR:
                raw, data = si(val), si(val)
            elif typ == T_BOOL:
                raw, data = 0xffffffff, 0xffffffff if val else 0
            else:
                raw, data = 0xffffffff, val
            ab += struct.pack('<IIIHBBI', ns, si(name), raw, 8, 0, typ, data)
        ext = struct.pack('<IIHHHHHH', 0xffffffff, si(tag), 20, 20, len(attrs), 0, 0, 0) + ab
        nodes += node(0x0102, ext)
        for k in kids:
            emit(k)
        nodes += node(0x0103, struct.pack('<II', 0xffffffff, si(tag)))

    emit(tree)
    nodes += node(0x0101, ns_ext)
    pool = string_pool(strings)
    resmap = struct.pack('<HHI', 0x0180, 8, 8 + 4 * len(attr_names)) + b''.join(
        struct.pack('<I', ATTR_IDS[n]) for n in attr_names)
    body = pool + resmap + nodes
    return struct.pack('<HHI', 0x0003, 8, 8 + len(body)) + body


def walk_attrs(el):
    tag, attrs, kids = el
    yield from attrs
    for k in kids:
        yield from walk_attrs(k)


def walk_tags(el):
    yield el[0]
    for k in el[2]:
        yield from walk_tags(k)


# ---------------------------------------------------------------- resources.arsc
ICON_PATH = 'res/drawable-xxxhdpi-v4/icon.png'
ICON_ID = 0x7f010000


def build_arsc():
    gpool = string_pool([ICON_PATH])
    tpool = string_pool(['drawable'])
    kpool = string_pool(['icon'])
    spec = struct.pack('<HHIBBHI', 0x0202, 16, 16 + 4, 1, 0, 0, 1) + struct.pack('<I', 0)
    config = bytearray(64)
    struct.pack_into('<I', config, 0, 64)
    struct.pack_into('<H', config, 14, 640)  # density xxxhdpi
    struct.pack_into('<H', config, 24, 4)    # sdkVersion v4 (matches -v4 qualifier)
    thdr = 8 + 1 + 1 + 2 + 4 + 4 + 64
    entry = struct.pack('<HHI', 8, 0, 0) + struct.pack('<HBBI', 8, 0, T_STR, 0)
    entries_start = thdr + 4
    tbody = struct.pack('<BBHII', 1, 0, 0, 1, entries_start) + bytes(config) + struct.pack('<I', 0) + entry
    typ = struct.pack('<HHI', 0x0201, thdr, 8 + len(tbody)) + tbody
    name = PKG.encode('utf-16-le').ljust(256, b'\0')
    phdr = 288
    pkg_body = tpool + kpool + spec + typ
    pkg = struct.pack('<HHII', 0x0200, phdr, phdr + len(pkg_body), 0x7f) + name + struct.pack(
        '<IIIII', phdr, 1, phdr + len(tpool), 1, 0) + pkg_body
    body = gpool + pkg
    return struct.pack('<HHII', 0x0002, 12, 12 + len(body), 1) + body


# ---------------------------------------------------------------- classes.dex
def uleb(n):
    out = b''
    while True:
        b = n & 0x7f
        n >>= 7
        if n:
            out += bytes([b | 0x80])
        else:
            return out + bytes([b])


ACT = 'Landroid/app/Activity;'
WV = 'Landroid/webkit/WebView;'
WS = 'Landroid/webkit/WebSettings;'
WIN = 'Landroid/view/Window;'
VIEW = 'Landroid/view/View;'
CTX = 'Landroid/content/Context;'
BUNDLE = 'Landroid/os/Bundle;'
STR = 'Ljava/lang/String;'
MAIN = 'L' + PKG.replace('.', '/') + '/MainActivity;'
URL = 'file:///android_asset/index.html'


def build_dex():
    # method refs: (class, name, return, (params...))
    M = {
        'act_init': (ACT, '<init>', 'V', ()),
        'act_onCreate': (ACT, 'onCreate', 'V', (BUNDLE,)),
        'act_onPause': (ACT, 'onPause', 'V', ()),
        'act_onResume': (ACT, 'onResume', 'V', ()),
        'act_reqFeat': (ACT, 'requestWindowFeature', 'Z', ('I',)),
        'act_getWindow': (ACT, 'getWindow', WIN, ()),
        'act_setContent': (ACT, 'setContentView', 'V', (VIEW,)),
        'win_addFlags': (WIN, 'addFlags', 'V', ('I',)),
        'wv_init': (WV, '<init>', 'V', (CTX,)),
        'wv_settings': (WV, 'getSettings', WS, ()),
        'wv_bg': (WV, 'setBackgroundColor', 'V', ('I',)),
        'wv_sysui': (WV, 'setSystemUiVisibility', 'V', ('I',)),
        'wv_load': (WV, 'loadUrl', 'V', (STR,)),
        'wv_onPause': (WV, 'onPause', 'V', ()),
        'wv_onResume': (WV, 'onResume', 'V', ()),
        'ws_js': (WS, 'setJavaScriptEnabled', 'V', ('Z',)),
        'ws_dom': (WS, 'setDomStorageEnabled', 'V', ('Z',)),
        'ws_media': (WS, 'setMediaPlaybackRequiresUserGesture', 'V', ('Z',)),
        'ws_file': (WS, 'setAllowFileAccess', 'V', ('Z',)),
        'main_init': (MAIN, '<init>', 'V', ()),
        'main_onCreate': (MAIN, 'onCreate', 'V', (BUNDLE,)),
        'main_onPause': (MAIN, 'onPause', 'V', ()),
        'main_onResume': (MAIN, 'onResume', 'V', ()),
    }
    FIELD = (MAIN, 'w', WV)

    def shorty(t):
        return 'L' if t[0] in 'L[' else t

    protos = sorted({(r, p) for (_, _, r, p) in M.values()})
    strings = set([URL, FIELD[1]])
    types = set([FIELD[0], FIELD[2]])
    for c, n, r, p in M.values():
        strings.add(n); types.add(c); types.add(r); types.update(p)
    for r, p in protos:
        strings.add(shorty(r) + ''.join(shorty(x) for x in p))
    strings.update(types)
    strings = sorted(strings, key=lambda s: s.encode('utf-16-be'))
    S = {s: i for i, s in enumerate(strings)}
    types = sorted(types, key=lambda t: S[t])
    Ty = {t: i for i, t in enumerate(types)}
    protos = sorted(protos, key=lambda rp: (Ty[rp[0]], [Ty[x] for x in rp[1]]))
    Pr = {rp: i for i, rp in enumerate(protos)}
    mlist = sorted(set(M.values()), key=lambda m: (Ty[m[0]], S[m[1]], Pr[(m[2], m[3])]))
    Mi = {k: mlist.index(v) for k, v in M.items()}
    F_IDX = 0

    # ---- bytecode
    def invoke(op, meth, regs):
        c = len(regs)
        r = list(regs) + [0] * (5 - c)
        return [op | (c << 12) | (r[4] << 8), Mi[meth], r[0] | (r[1] << 4) | (r[2] << 8) | (r[3] << 12)]

    IV, IS, ID = 0x6e, 0x6f, 0x70
    const4 = lambda a, v: [0x12 | (a << 8) | ((v & 0xf) << 12)]
    const16 = lambda a, v: [0x13 | (a << 8), v & 0xffff]
    const32 = lambda a, v: [0x14 | (a << 8), v & 0xffff, (v >> 16) & 0xffff]
    mro = lambda a: [0x0c | (a << 8)]
    ret = [0x000e]

    # <init>: registers 1 (p0=v0)
    init_code = (1, 1, 1, invoke(ID, 'act_init', [0]) + ret)
    # onCreate: v0..v3 locals, v4=this, v5=bundle
    oc = []
    oc += invoke(IS, 'act_onCreate', [4, 5])
    oc += const4(0, 1) + invoke(IV, 'act_reqFeat', [4, 0])
    oc += invoke(IV, 'act_getWindow', [4]) + mro(0)
    oc += const16(1, 0x480) + invoke(IV, 'win_addFlags', [0, 1])          # FULLSCREEN | KEEP_SCREEN_ON
    oc += [0x22 | (0 << 8), Ty[WV]] + invoke(ID, 'wv_init', [0, 4])       # new WebView(this)
    oc += [0x5b | (0 << 8) | (4 << 12), F_IDX]                             # this.w = v0
    oc += invoke(IV, 'wv_settings', [0]) + mro(1)
    oc += const4(2, 1) + const4(3, 0)
    oc += invoke(IV, 'ws_js', [1, 2]) + invoke(IV, 'ws_dom', [1, 2])
    oc += invoke(IV, 'ws_media', [1, 3]) + invoke(IV, 'ws_file', [1, 2])
    oc += const32(1, 0xff120d19) + invoke(IV, 'wv_bg', [0, 1])
    oc += const16(1, 0x1706) + invoke(IV, 'wv_sysui', [0, 1])              # immersive sticky
    oc += invoke(IV, 'act_setContent', [4, 0])
    oc += [0x1a | (1 << 8), S[URL]] + invoke(IV, 'wv_load', [0, 1])
    oc += ret
    oncreate_code = (6, 2, 2, oc)

    def lifecycle(sup, wvm):
        c = invoke(IS, sup, [1])
        c += [0x54 | (0 << 8) | (1 << 12), F_IDX]                             # v0 = this.w
        br = len(c)
        c += [0x38 | (0 << 8), 0]                                             # if-eqz v0, -> return
        c += invoke(IV, wvm, [0])
        c += ret
        c[br + 1] = (len(c) - 1) - br
        return c

    def lifecycle_resume():
        c = invoke(IS, 'act_onResume', [2])
        c += [0x54 | (0 << 8) | (2 << 12), F_IDX]
        c += [0x38 | (0 << 8), 0]
        br = len(c) - 2
        c += invoke(IV, 'wv_onResume', [0])
        c += const16(1, 0x1706) + invoke(IV, 'wv_sysui', [0, 1])
        c += ret
        c[br + 1] = (len(c) - 1) - br
        return c

    onpause_code = (2, 1, 1, lifecycle('act_onPause', 'wv_onPause'))
    onresume_code = (3, 1, 2, lifecycle_resume())

    # ---- layout
    out = bytearray(0x70)
    def align(n=4):
        while len(out) % n:
            out.append(0)

    string_ids_off = len(out); out += bytes(4 * len(strings))
    type_ids_off = len(out)
    for t in types:
        out += struct.pack('<I', S[t])
    proto_ids_off = len(out); out += bytes(12 * len(protos))
    field_ids_off = len(out)
    out += struct.pack('<HHI', Ty[FIELD[0]], Ty[FIELD[2]], S[FIELD[1]])
    method_ids_off = len(out)
    for c, n, r, p in mlist:
        out += struct.pack('<HHI', Ty[c], Pr[(r, p)], S[n])
    class_defs_off = len(out); out += bytes(32)
    data_off = len(out)

    # code items
    code_offs = {}
    code_start = None
    for key, (regs, ins, outs, insns) in [('main_init', init_code), ('main_onCreate', oncreate_code),
                                          ('main_onPause', onpause_code), ('main_onResume', onresume_code)]:
        align()
        if code_start is None:
            code_start = len(out)
        code_offs[key] = len(out)
        out += struct.pack('<HHHHII', regs, ins, outs, 0, 0, len(insns))
        out += b''.join(struct.pack('<H', u & 0xffff) for u in insns)
    # type lists
    align()
    tl_start = len(out)
    tl_off = {}
    for r, p in protos:
        if p and p not in tl_off:
            align()
            tl_off[p] = len(out)
            out += struct.pack('<I', len(p)) + b''.join(struct.pack('<H', Ty[x]) for x in p)
    align()
    # string data
    sd_start = len(out)
    sd_off = []
    for s in strings:
        sd_off.append(len(out))
        out += uleb(len(s.encode('utf-16-le')) // 2) + s.encode('utf-8') + b'\0'
    # class data
    cd_off = len(out)
    direct = [('main_init', 0x10001)]
    virtual = sorted([('main_onCreate', 0x4), ('main_onPause', 0x4), ('main_onResume', 0x4)], key=lambda m: Mi[m[0]])
    out += uleb(0) + uleb(1) + uleb(len(direct)) + uleb(len(virtual))
    out += uleb(F_IDX) + uleb(0x2)
    prev = 0
    for k, fl in direct:
        out += uleb(Mi[k] - prev) + uleb(fl) + uleb(code_offs[k]); prev = Mi[k]
    prev = 0
    for k, fl in virtual:
        out += uleb(Mi[k] - prev) + uleb(fl) + uleb(code_offs[k]); prev = Mi[k]
    # map list
    align()
    map_off = len(out)
    items = [(0x0000, 1, 0), (0x0001, len(strings), string_ids_off), (0x0002, len(types), type_ids_off),
             (0x0003, len(protos), proto_ids_off), (0x0004, 1, field_ids_off), (0x0005, len(mlist), method_ids_off),
             (0x0006, 1, class_defs_off), (0x2001, 4, code_start), (0x1001, len(tl_off), tl_start),
             (0x2002, len(strings), sd_start), (0x2000, 1, cd_off), (0x1000, 1, map_off)]
    items = [i for i in items if i[1]]
    items.sort(key=lambda i: i[2])
    out += struct.pack('<I', len(items)) + b''.join(struct.pack('<HHII', t, 0, n, o) for t, n, o in items)

    # patch tables
    for i, o in enumerate(sd_off):
        struct.pack_into('<I', out, string_ids_off + 4 * i, o)
    for i, (r, p) in enumerate(protos):
        sh = shorty(r) + ''.join(shorty(x) for x in p)
        struct.pack_into('<III', out, proto_ids_off + 12 * i, S[sh], Ty[r], tl_off.get(p, 0))
    struct.pack_into('<IIIIIIII', out, class_defs_off, Ty[MAIN], 0x1, Ty[ACT], 0, 0xffffffff, 0, cd_off, 0)
    # header
    hdr = struct.pack('<8s4x20x' + 'I' * 20, b'dex\n035\0', len(out), 0x70, 0x12345678, 0, 0, map_off,
                      len(strings), string_ids_off, len(types), type_ids_off, len(protos), proto_ids_off,
                      1, field_ids_off, len(mlist), method_ids_off, 1, class_defs_off,
                      len(out) - data_off, data_off)
    out[0:0x70] = hdr
    out[12:32] = hashlib.sha1(bytes(out[32:])).digest()
    out[8:12] = struct.pack('<I', zlib.adler32(bytes(out[12:])) & 0xffffffff)
    return bytes(out)


# ---------------------------------------------------------------- package
def main():
    dist = os.path.join(HERE, 'dist')
    os.makedirs(dist, exist_ok=True)
    out_unsigned = os.path.join(dist, 'kotopad-unsigned.apk')
    with zipfile.ZipFile(out_unsigned, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('AndroidManifest.xml', build_manifest(ICON_ID))
        z.writestr('classes.dex', build_dex())
        z.writestr(zipfile.ZipInfo('resources.arsc'), build_arsc(), compress_type=zipfile.ZIP_STORED)
        z.write(os.path.join(HERE, 'icon.png'), ICON_PATH, compress_type=zipfile.ZIP_STORED)
        z.write(os.path.join(ROOT, 'index.html'), 'assets/index.html')
        fonts = os.path.join(ROOT, 'fonts')
        for f in sorted(os.listdir(fonts)):
            if f.endswith('.woff2'):
                z.write(os.path.join(fonts, f), 'assets/fonts/' + f)
    print('wrote', out_unsigned, 'version', VERSION_NAME, VERSION_CODE)


if __name__ == '__main__':
    main()

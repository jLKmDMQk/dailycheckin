#!/usr/bin/env python3
"""
new Env('网上国网每日签到');
cron: 0 5 0 * * *

独立版网上国网 (国家电网 95598) 每日签到脚本 (适用于青龙面板 / 本地定时任务)
使用手机号与密码自动登录并缓存会话凭证, 免抓包每日签到领取签到金并查询余额。
协议实现基于开源项目 hass-state-grid (MIT License, Copyright (c) 2026 stevenjoezhang)。

环境变量说明:
1. SGCC_ACCOUNT (必填, 同时兼容 SGCC_PHONE + SGCC_PASSWORD)
   - 格式 A (推荐, 单账号或多账号换行/&分隔): 手机号#密码
     例如: 13800138000#MyPassword123
   - 格式 B (JSON 数组):
     [{"phone": "13800138000", "password": "MyPassword123", "sms": "", "name": "主号", "proxy": ""}]
   - 格式 C (兼容模式): SGCC_PHONE 与 SGCC_PASSWORD
2. SGCC_SMS (可选)
   - 首次新设备登录若触发 4006 短信验证, 脚本会自动发送短信验证码;
     15 分钟内把收到的 6 位验证码填入 SGCC_SMS (或对应账号 JSON 的 sms 字段) 再手动运行一次即可完成认证。
3. SGCC_STATE_FILE (可选)
   - 登录凭证与设备配置持久化路径, 默认脚本同目录 .ql_sgcc_state.json (权限 600)
4. SGCC_PROXY (可选)
   - 代理地址 (建议国内直连, 境外代理容易触发国网网关风控 RK001)
5. SGCC_RETRY (可选)
   - 网络异常或 429/5xx 时的自动重试次数, 默认 3 次 (指数退避 2s/4s/8s)
6. SGCC_NOTIFY_TITLE (可选)
   - 推送通知标题, 默认为「网上国网每日签到」
"""

import base64
import hashlib
import hmac
import importlib
import importlib.util
import json
import os
import re
import secrets
import struct
import sys
import threading
import time
import zlib
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import requests
import urllib3

CN_TZ = timezone(timedelta(hours=8))
MASK32 = 0xFFFFFFFF
MASK64 = (1 << 64) - 1


def resolve_tls_verify(env_key):
    raw = (os.getenv(env_key) or os.getenv("INSECURE_TLS") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        urllib3.disable_warnings()
        return False
    return True


def load_ql_notify():
    os.environ["HITOKOTO"] = "false"
    script_dir = os.path.dirname(os.path.abspath(__file__))
    search_dirs = [
        os.getenv("QINGLONG_NOTIFY_DIR", "").strip(),
        script_dir,
        os.path.dirname(script_dir),
        os.path.dirname(os.path.dirname(script_dir)),
        "/ql/data/scripts",
        "/ql/scripts",
    ]
    seen = set()
    for folder in search_dirs:
        if not folder or folder in seen or not os.path.isdir(folder):
            continue
        seen.add(folder)
        for filename in ("notify.py", "sendNotify.py"):
            file_path = os.path.join(folder, filename)
            if not os.path.isfile(file_path):
                continue
            try:
                if folder not in sys.path:
                    sys.path.insert(0, folder)
                spec = importlib.util.spec_from_file_location("_ql_notify", file_path)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                if hasattr(module, "send"):
                    if isinstance(getattr(module, "push_config", None), dict):
                        module.push_config["HITOKOTO"] = False
                    return module.send, file_path
            except Exception as exc:
                print(f"加载青龙通知模块 {file_path} 失败: {type(exc).__name__}")
    try:
        module = importlib.import_module("notify")
        if hasattr(module, "send"):
            if isinstance(getattr(module, "push_config", None), dict):
                module.push_config["HITOKOTO"] = False
            return module.send, "notify"
    except ImportError:
        pass
    return None, ""


def _call_ql_notify(send_fn, title, content):
    thread_errors = []
    prev_hook = getattr(threading, "excepthook", None)

    def _capture_thread_exc(args):
        tname = getattr(getattr(args, "thread", None), "name", "") or "notify"
        ename = getattr(getattr(args, "exc_type", None), "__name__", "Exception")
        thread_errors.append(f"{tname}:{ename}")

    if prev_hook is not None:
        threading.excepthook = _capture_thread_exc
    try:
        send_fn(title, content)
    finally:
        if prev_hook is not None:
            threading.excepthook = prev_hook
    return thread_errors


def send_notification(title, content):
    notify_retry_delays = (3, 6, 12)
    send_fn, source = load_ql_notify()
    if send_fn is not None:
        for attempt in range(len(notify_retry_delays) + 1):
            thread_errors = []
            try:
                thread_errors = _call_ql_notify(send_fn, title, content)
            except Exception as exc:
                err_desc = type(exc).__name__
            else:
                if not thread_errors:
                    print(f"通知推送: 已通过 {source} 发送")
                    return
                err_desc = ", ".join(thread_errors)
            if attempt < len(notify_retry_delays):
                delay = notify_retry_delays[attempt]
                print(f"通知推送失败 ({source}, {err_desc})，{delay}s 后重试")
                time.sleep(delay)
                continue
            print(f"通知推送失败 ({source}): {err_desc}")
            if thread_errors:
                return

    tg_token = (os.getenv("TG_BOT_TOKEN") or "").strip()
    tg_user_id = (os.getenv("TG_USER_ID") or "").strip()
    if tg_token and tg_user_id:
        api_host = (os.getenv("TG_API_HOST") or "https://api.telegram.org").strip().rstrip("/")
        if not api_host.startswith(("http://", "https://")):
            api_host = f"https://{api_host}"
        tg_proxy = (os.getenv("TG_PROXY") or "").strip()
        proxies = {"http": tg_proxy, "https": tg_proxy} if tg_proxy else None
        for attempt in range(len(notify_retry_delays) + 1):
            try:
                resp = requests.post(
                    f"{api_host}/bot{tg_token}/sendMessage",
                    data={"chat_id": tg_user_id, "text": f"{title}\n\n{content}"},
                    proxies=proxies,
                    timeout=15,
                )
                resp.raise_for_status()
                print("通知推送: 已通过 Telegram Bot 发送")
                return
            except Exception as exc:
                if attempt < len(notify_retry_delays):
                    delay = notify_retry_delays[attempt]
                    print(f"Telegram 推送失败 ({type(exc).__name__})，{delay}s 后重试")
                    time.sleep(delay)
                    continue
                print(f"Telegram 推送失败: {type(exc).__name__}")
                return

    print("通知推送: 未找到青龙 notify.py 且未配置 TG_BOT_TOKEN/TG_USER_ID，跳过推送")



def _rotl32(val, bits):
    bits &= 31
    return ((val << bits) | (val >> (32 - bits))) & MASK32


# ===== SM3 (GB/T 32905-2016) =====
def sm3_digest(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    bit_len = len(data) * 8
    pad_len = (56 - (len(data) + 1)) % 64
    padded = data + b"\x80" + (b"\x00" * pad_len) + struct.pack(">Q", bit_len)

    iv = [
        0x7380166F,
        0x4914B2B9,
        0x172442D7,
        0xDA8A0600,
        0xA96F30BC,
        0x163138AA,
        0xE38DEE4D,
        0xB0FB0E4E,
    ]
    for offset in range(0, len(padded), 64):
        w = list(struct.unpack(">16I", padded[offset : offset + 64]))
        for i in range(16, 68):
            x = w[i - 16] ^ w[i - 9] ^ _rotl32(w[i - 3], 15)
            p1 = x ^ _rotl32(x, 15) ^ _rotl32(x, 23)
            w.append((p1 ^ _rotl32(w[i - 13], 7) ^ w[i - 6]) & MASK32)
        w1 = [(w[i] ^ w[i + 4]) & MASK32 for i in range(64)]

        a, b, c, d, e, f, g, h = iv
        for j in range(64):
            tj = 0x79CC4519 if j < 16 else 0x7A879D8A
            ss1 = _rotl32((_rotl32(a, 12) + e + _rotl32(tj, j)) & MASK32, 7)
            ss2 = (ss1 ^ _rotl32(a, 12)) & MASK32
            if j < 16:
                ff = a ^ b ^ c
                gg = e ^ f ^ g
            else:
                ff = (a & b) | (a & c) | (b & c)
                gg = (e & f) | ((~e & MASK32) & g)
            tt1 = (ff + d + ss2 + w1[j]) & MASK32
            tt2 = (gg + h + ss1 + w[j]) & MASK32
            d = c
            c = _rotl32(b, 9)
            b = a
            a = tt1
            h = g
            g = _rotl32(f, 19)
            f = e
            e = (tt2 ^ _rotl32(tt2, 9) ^ _rotl32(tt2, 17)) & MASK32
        iv = [x ^ y for x, y in zip(iv, (a, b, c, d, e, f, g, h))]
    return struct.pack(">8I", *iv)


def sm3_hex(data):
    return sm3_digest(data).hex()


def sm3_kdf(z_bytes, klen):
    out = bytearray()
    ct = 1
    while len(out) < klen:
        out.extend(sm3_digest(z_bytes + struct.pack(">I", ct)))
        ct += 1
    return bytes(out[:klen])


# ===== SM4 ECB PKCS7 (GB/T 32907-2016, algebraic S-box) =====
def _build_sm4_sbox():
    def gf_mul(a, b):
        res = 0
        for _ in range(8):
            if b & 1:
                res ^= a
            hi = a & 0x80
            a = (a << 1) & 0xFF
            if hi:
                a ^= 0xF5
            b >>= 1
        return res

    def gf_inv(a):
        if a == 0:
            return 0
        res, base, exp = 1, a, 254
        while exp:
            if exp & 1:
                res = gf_mul(res, base)
            base = gf_mul(base, base)
            exp >>= 1
        return res

    def affine(x):
        out = 0
        row = 0xA7
        for i in range(8):
            bit = bin(row & x).count("1") & 1
            out |= bit << i
            row = ((row << 1) | (row >> 7)) & 0xFF
        return out ^ 0xD3

    return bytes(affine(gf_inv(affine(i))) for i in range(256))


_SM4_SBOX = _build_sm4_sbox()
_SM4_FK = (0xA3B1BAC6, 0x56AA3350, 0x677D9197, 0xB27022DC)
_SM4_CK = tuple(
    ((((4 * i) * 7) & 0xFF) << 24)
    | ((((4 * i + 1) * 7) & 0xFF) << 16)
    | ((((4 * i + 2) * 7) & 0xFF) << 8)
    | (((4 * i + 3) * 7) & 0xFF)
    for i in range(32)
)


def _sm4_tau(word):
    return (
        (_SM4_SBOX[(word >> 24) & 0xFF] << 24)
        | (_SM4_SBOX[(word >> 16) & 0xFF] << 16)
        | (_SM4_SBOX[(word >> 8) & 0xFF] << 8)
        | _SM4_SBOX[word & 0xFF]
    )


def _sm4_round_keys(key_bytes):
    mk = struct.unpack(">4I", key_bytes)
    k = [mk[i] ^ _SM4_FK[i] for i in range(4)]
    rk = []
    for i in range(32):
        b = _sm4_tau(k[i + 1] ^ k[i + 2] ^ k[i + 3] ^ _SM4_CK[i])
        r = (k[i] ^ b ^ _rotl32(b, 13) ^ _rotl32(b, 23)) & MASK32
        k.append(r)
        rk.append(r)
    return rk


def _sm4_crypt_block(rk, block, encrypt=True):
    x = list(struct.unpack(">4I", block))
    for i in range(32):
        key_word = rk[i] if encrypt else rk[31 - i]
        b = _sm4_tau(x[i + 1] ^ x[i + 2] ^ x[i + 3] ^ key_word)
        l_val = (b ^ _rotl32(b, 2) ^ _rotl32(b, 10) ^ _rotl32(b, 18) ^ _rotl32(b, 24)) & MASK32
        x.append((x[i] ^ l_val) & MASK32)
    return struct.pack(">4I", x[35], x[34], x[33], x[32])


def sm4_encrypt_hex(plaintext, key_text):
    raw = plaintext.encode("utf-8") if isinstance(plaintext, str) else plaintext
    rk = _sm4_round_keys(key_text[:16].encode("ascii"))
    pad = 16 - (len(raw) % 16)
    padded = raw + bytes([pad] * pad)
    out = b"".join(_sm4_crypt_block(rk, padded[i : i + 16], True) for i in range(0, len(padded), 16))
    return out.hex().upper()


def sm4_decrypt_hex(hex_data, key_text):
    raw = bytes.fromhex(hex_data)
    rk = _sm4_round_keys(key_text[:16].encode("ascii"))
    out = b"".join(_sm4_crypt_block(rk, raw[i : i + 16], False) for i in range(0, len(raw), 16))
    pad = out[-1]
    return out[:-pad] if 1 <= pad <= 16 else out


# ===== AES-256 ECB PKCS7 (algebraic S-box) =====
def _build_aes_sbox():
    sbox = bytearray(256)
    p, q = 1, 1
    while True:
        p = (p ^ (p << 1) ^ (0x11B if p & 0x80 else 0)) & 0xFF
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        xf = q ^ ((q << 1) | (q >> 7)) ^ ((q << 2) | (q >> 6)) ^ ((q << 3) | (q >> 5)) ^ ((q << 4) | (q >> 4))
        sbox[p] = (xf ^ 0x63) & 0xFF
        if p == 1:
            break
    sbox[0] = 0x63
    return bytes(sbox)


_AES_SBOX = _build_aes_sbox()


def _xtime(a):
    return ((a << 1) ^ (0x11B if a & 0x80 else 0)) & 0xFF


def _aes256_expand(key_bytes):
    nk, nr = 8, 14
    rcon = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36, 0x6C, 0xD8, 0xAB, 0x4D)
    w = bytearray(4 * 4 * (nr + 1))
    w[:32] = key_bytes
    for i in range(nk, 4 * (nr + 1)):
        tmp = list(w[(i - 1) * 4 : i * 4])
        if i % nk == 0:
            tmp = [_AES_SBOX[tmp[1]] ^ rcon[i // nk - 1], _AES_SBOX[tmp[2]], _AES_SBOX[tmp[3]], _AES_SBOX[tmp[0]]]
        elif i % nk == 4:
            tmp = [_AES_SBOX[b] for b in tmp]
        for k in range(4):
            w[i * 4 + k] = w[(i - nk) * 4 + k] ^ tmp[k]
    return bytes(w), nr


def aes256_ecb_encrypt(data_bytes, key_bytes):
    w, nr = _aes256_expand(key_bytes)
    pad = 16 - (len(data_bytes) % 16)
    padded = data_bytes + bytes([pad] * pad)
    out = bytearray()
    shift_idx = (0, 5, 10, 15, 4, 9, 14, 3, 8, 13, 2, 7, 12, 1, 6, 11)
    for offset in range(0, len(padded), 16):
        st = [padded[offset + k] ^ w[k] for k in range(16)]
        for r in range(1, nr):
            st = [_AES_SBOX[b] for b in st]
            st = [st[idx] for idx in shift_idx]
            for c in range(4):
                o = c * 4
                a0, a1, a2, a3 = st[o], st[o + 1], st[o + 2], st[o + 3]
                st[o] = _xtime(a0) ^ _xtime(a1) ^ a1 ^ a2 ^ a3
                st[o + 1] = a0 ^ _xtime(a1) ^ _xtime(a2) ^ a2 ^ a3
                st[o + 2] = a0 ^ a1 ^ _xtime(a2) ^ _xtime(a3) ^ a3
                st[o + 3] = _xtime(a0) ^ a0 ^ a1 ^ a2 ^ _xtime(a3)
            rk_off = r * 16
            st = [st[k] ^ w[rk_off + k] for k in range(16)]
        st = [_AES_SBOX[b] for b in st]
        st = [st[idx] for idx in shift_idx]
        rk_off = nr * 16
        out.extend(st[k] ^ w[rk_off + k] for k in range(16))
    return bytes(out)


# ===== SM2 (GB/T 32918-2016) =====
_SM2_P = 0xFFFFFFFEFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF00000000FFFFFFFFFFFFFFFF
_SM2_A = 0xFFFFFFFEFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF00000000FFFFFFFFFFFFFFFC
_SM2_G = (
    0x32C4AE2C1F1981195F9904466A39C9948FE30BBFF2660BE1715A4589334C74C7,
    0xBC3736A2F4F6779C59BDCEE36B692153D0A9877CC62A474002DF32E52139F0A0,
)


def _pt_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % _SM2_P == 0:
        return None
    if x1 == x2 and y1 == y2:
        lam = ((3 * x1 * x1 + _SM2_A) * pow(2 * y1, -1, _SM2_P)) % _SM2_P
    else:
        lam = ((y2 - y1) * pow((x2 - x1) % _SM2_P, -1, _SM2_P)) % _SM2_P
    x3 = (lam * lam - x1 - x2) % _SM2_P
    y3 = (lam * (x1 - x3) - y1) % _SM2_P
    return x3, y3


def _pt_mul(k, point):
    res = None
    addend = point
    while k > 0:
        if k & 1:
            res = _pt_add(res, addend)
        addend = _pt_add(addend, addend)
        k >>= 1
    return res


def sm2_encrypt_key(key_text, server_pub_hex):
    msg = key_text.encode("utf-8")
    pub = server_pub_hex[2:] if len(server_pub_hex) == 130 else server_pub_hex
    pub_pt = (int(pub[:64], 16), int(pub[64:], 16))
    while True:
        k = int.from_bytes(secrets.token_bytes(32), "big") % _SM2_P
        if k == 0:
            continue
        c1 = _pt_mul(k, _SM2_G)
        xy = _pt_mul(k, pub_pt)
        if not c1 or not xy:
            continue
        x2 = xy[0].to_bytes(32, "big")
        y2 = xy[1].to_bytes(32, "big")
        t = sm3_kdf(x2 + y2, len(msg))
        if any(t):
            c2 = bytes(a ^ b for a, b in zip(msg, t))
            c3 = sm3_digest(x2 + msg + y2)
            return "04" + (c1[0].to_bytes(32, "big") + c1[1].to_bytes(32, "big") + c3 + c2).hex()


def sm2_decrypt_key(wrap_hex, priv_hex):
    w = wrap_hex[2:] if wrap_hex.lower().startswith("04") else wrap_hex
    c1 = (int(w[:64], 16), int(w[64:128], 16))
    c2 = bytes.fromhex(w[192:])
    xy = _pt_mul(int(priv_hex, 16), c1)
    t = sm3_kdf(xy[0].to_bytes(32, "big") + xy[1].to_bytes(32, "big"), len(c2))
    return bytes(a ^ b for a, b in zip(c2, t))


# ===== Turing Device Token (JCE + XXTEA + RSA) =====
_TURING_MUL = 0xC6A4A7935BD1E995
_TURING_RSA_N = int(
    "0xb595f83a8a0ee3c16261addfc3353e7e13c73b762c3013f53225752a9fa8b0d0"
    "c33ed7f810f0a3bb323be5e6bef036eaf2e41e0975accd2a565161f573617492"
    "197904e0b30cbc9dd7aea2e079e1de3596dcf36ef444e1f3569987d737e7753e"
    "7367e893f9cf71ea661a6de3977199adcc6937dff6c1870297eb744d6473f8fb"
    "93367d17f3f51fe229e6c5424359c95985aa3ca18299334f6b1fa2d16198accc"
    "057d1e93b76fd385774fbf040453a9dfaa51b7ce6cc8778c6bc84148ec6e9213"
    "fadb4f96a4b84728953d4546d60c98b92fbf5cd5db079f4c90c968ac8ce3edeb"
    "2f0bde85e4e6399ca97b86faee15f1ef1296e8e0e2f88e6bde00c520bb871225",
    16,
)
_REF_NATIVE = {
    "21": "0",
    "108": "5",
    "7": "",
    "10": "5939.59,5939.59",
    "105": "100",
    "14": "1080*2154",
    "101": "0",
    "152": "0",
    "103": "0",
    "104": "2",
    "33": "33",
    "11": (
        "type=1:name=Goldfish 3-axis Accelerometer:vendor=The Android Open Source Project:resolution=2.480159E-4:,"
        "type=4:name=Goldfish 3-axis Gyroscope:vendor=The Android Open Source Project:resolution=0.001:,"
        "type=2:name=Goldfish 3-axis Magnetic field sensor:vendor=The Android Open Source Project:resolution=0.5:,"
        "type=5:name=Goldfish Light sensor:vendor=The Android Open Source Project:resolution=1.0:,"
        "type=6:name=Goldfish Pressure sensor:vendor=The Android Open Source Project:resolution=1.0:,"
    ),
    "24": "sdk_gphone64_arm64",
    "12": "",
    "23": "google",
    "8": "google/sdk_gphone64_arm64/emu64a:13/TE1A.240213.009/12342917:userdebug/dev-keys",
    "13": "1000.0",
    "25": "13",
    "20": "0",
    "100": "",
    "22": "",
    "102": "0",
    "106": "",
    "115": "",
    "113": "0",
    "114": "0",
    "44": "",
    "35": "",
    "42": "Google",
    "107": "com.sgcc.wsgw.cn_DAB5608ECD1ABEF80E5FA277CF3B8D50",
    "200": "32,2,3,4,36,5,6,40,136,43,45,143,144,10002,19,10003",
    "116": "",
    "117": "1",
    "45": "",
    "118": "v4;-1_v6;-1",
    "120": (
        "rwxp;/apex/com.android.art/lib64/libart.so,"
        "rwxp;/apex/com.android.runtime/lib64/bionic/libdl.so,"
        "rwxp;/system/lib64/libz.so"
    ),
    "121": "",
    "122": "",
    "135": (
        "tmpfs:/dev:tmpfs:rw&seclabel&nosuid&relatime&mode=755,"
        "tmpfs:/mnt:tmpfs:rw&seclabel&nosuid&nodev&noexec&relatime&mode=755&gid=1000,"
        "/dev/fuse:/mnt/installer/0/emulated:fuse:rw&lazytime&nosuid&nodev&noexec&noatime&user_id=0&group_id=0&allow_other,"
        "/dev/block/platform/a003c00.virtio_mmio/by-name/metadata:/metadata:ext4:rw&seclabel&nosuid&nodev&noatime,"
        "tmpfs:/apex:tmpfs:rw&seclabel&nosuid&nodev&noexec&relatime&mode=755,"
        "tmpfs:/apex/apex-info-list.xml:tmpfs:rw&seclabel&nosuid&nodev&noexec&relatime&mode=755,"
        "/dev/fuse:/storage/emulated:fuse:rw&lazytime&nosuid&nodev&noexec&noatime&user_id=0&group_id=0&allow_other,"
        "tmpfs:/data/data:tmpfs:rw&seclabel&nosuid&nodev&noexec&relatime&mode=751,"
        "tmpfs:/data/user:tmpfs:rw&seclabel&nosuid&nodev&noexec&relatime&mode=751,"
        "tmpfs:/data/user_de:tmpfs:rw&seclabel&nosuid&nodev&noexec&relatime&mode=751,"
        "tmpfs:/data/misc/profiles/cur:tmpfs:rw&seclabel&nosuid&nodev&noexec&relatime&mode=751,"
        "tmpfs:/data/misc/profiles/ref:tmpfs:rw&seclabel&nosuid&nodev&noexec&relatime&mode=751,"
        "/dev/block/loop::13,/dev/block/dm::71"
    ),
    "124": "",
    "131": "0,0,Built-in Screen,1080x2220,131,1,0,",
    "137": "-8233870966039513836:enforcing,7247450386580705748:0,3920320800439300925:T-Mobile",
    "133": "android.content.pm.IPackageManager$Stub$Proxy,,",
    "140": "0,0,,0,,",
    "138": "5,1",
    "149": "en-US",
    "150": "Asia/Shanghai",
    "151": "310260",
    "9": (
        "/dev/block/dm-0:802660,tmpfs:1006268,tmpfs:1006268,/dev/block/dm-4:98620,"
        "/dev/block/dm-3:2122372,/dev/block/dm-2:175392,tmpfs:1006268,/dev/block/loop4:784,"
    ),
    "15": "Ring_Synth_04.ogg",
    "46": "0",
    "51": "",
}
_JAVA_PERF_ORDER = (
    133,
    138,
    140,
    -17,
    17,
    145,
    146,
    149,
    22,
    150,
    151,
    24,
    100,
    101,
    102,
    103,
    104,
    105,
    106,
    107,
    44,
    113,
    114,
    115,
    116,
    117,
    118,
    120,
    122,
    "s9",
)
_JAVA_PERF_REF = {
    "133": 0,
    "138": 1,
    "140": 0,
    "-17": 0,
    "17": 1,
    "145": 0,
    "146": 0,
    "149": 0,
    "22": 1,
    "150": 0,
    "151": 0,
    "24": 0,
    "100": 6,
    "101": 114,
    "102": 0,
    "103": 0,
    "104": 0,
    "105": 0,
    "106": 3,
    "107": 0,
    "44": 0,
    "113": 2,
    "114": 1,
    "115": 1,
    "116": 0,
    "117": 0,
    "118": 0,
    "120": 8,
    "122": 0,
    "s9": 1,
}
_NATIVE_PERF_ORDER = (
    21,
    7,
    10,
    14,
    33,
    11,
    24,
    12,
    23,
    8,
    13,
    25,
    20,
    35,
    42,
    121,
    135,
    124,
    125,
    129,
    131,
    134,
    132,
    137,
    142,
    141,
    9,
    15,
    16,
)
_NATIVE_PERF_REF = {
    21: 1,
    7: 0,
    10: 3,
    14: 0,
    33: 0,
    11: 0,
    24: 0,
    12: 0,
    23: 0,
    8: 0,
    13: 0,
    25: 0,
    20: 0,
    35: 0,
    42: 0,
    121: 1,
    135: 2,
    124: 0,
    125: 0,
    129: 0,
    131: 0,
    134: 0,
    132: 0,
    137: 1,
    142: 0,
    141: 0,
    9: 16,
    15: 0,
    16: 0,
}
_PROC_TPL = (
    (-1, 3, 1000, 17, 0, 438, 3),
    (-1, 1, 0, 20, 0, 493, 3),
    (1, 1, 1000, 1864, 1036632, 420, 2),
    (-1, 1, 0, 20, 0, 493, 2),
    (1, 3, 1000, 17, 0, 438, 3),
    (1, 1, None, 19, 0, 292, 6),
    (-1, 1, None, 19, 0, 292, 6),
)


def turing_hash64(data, seed=0):
    if isinstance(data, str):
        data = data.encode("utf-8")
    state = (((len(data) * _TURING_MUL) & MASK64) ^ (seed & MASK32)) & MASK64
    blocks = len(data) // 8
    for i in range(blocks):
        word = int.from_bytes(data[i * 8 : i * 8 + 8], "little")
        word = (word * _TURING_MUL) & MASK64
        word = (word ^ (word >> 47)) & MASK64
        word = (word * _TURING_MUL) & MASK64
        state = ((word ^ state) * _TURING_MUL) & MASK64
    tail = data[blocks * 8 :]
    tlen = len(tail)
    if tlen >= 7:
        state ^= tail[6] << 48
    if tlen >= 6:
        state ^= tail[5] << 40
    if tlen >= 5:
        state ^= tail[4] << 32
    if tlen >= 4:
        state ^= tail[3] << 24
    if tlen >= 3:
        state ^= tail[2] << 16
    if tlen >= 2:
        state ^= 0x118727C03FB9FFC6 & (tail[1] << 8)
    if tlen >= 1:
        state ^= tail[0]
        state = (state * _TURING_MUL) & MASK64
    state = (state ^ (state >> 47)) & MASK64
    state = (state * _TURING_MUL) & MASK64
    return (state ^ (state >> 47)) & MASK64


def xxtea_encrypt(plain, key_bytes):
    if not plain:
        return plain
    count = (len(plain) // 4) + (1 if len(plain) % 4 == 0 else 2)
    values = [0] * count
    for i, b in enumerate(plain):
        values[i >> 2] = (values[i >> 2] | (b << ((i % 4) * 8))) & MASK32
    values[count - 1] = len(plain)

    mat = key_bytes if key_bytes else b"DFG#$%^#%$RGHR(&*M<><"
    if len(mat) > 16:
        mat = hashlib.md5(mat).digest()
    mat = mat[:16].ljust(16, b"\x00")
    key = struct.unpack("<4I", mat)

    def mx(total, y, z, p, e):
        part1 = (((z >> 5) ^ ((y << 2) & MASK32)) + ((y >> 3) ^ ((z << 4) & MASK32))) & MASK32
        part2 = ((y ^ total) + (z ^ key[(p & 3) ^ e])) & MASK32
        return (part1 ^ part2) & MASK32

    n = count - 1
    rounds = 6 + (52 // (n + 1))
    total = 0
    z = values[n]
    while rounds > 0:
        total = (total + 0x9E3779B9) & MASK32
        e = (total >> 2) & 3
        for p in range(n):
            y = values[p + 1]
            values[p] = (values[p] + mx(total, y, z, p, e)) & MASK32
            z = values[p]
        y = values[0]
        values[n] = (values[n] + mx(total, y, z, n, e)) & MASK32
        z = values[n]
        rounds -= 1
    return struct.pack(f"<{count}I", *values)


def _turing_rsa_encrypt(msg_bytes):
    size = 256
    pad_len = size - len(msg_bytes) - 3
    pad = bytearray()
    while len(pad) < pad_len:
        b = secrets.token_bytes(1)[0]
        if b != 0:
            pad.append(b)
    em = b"\x00\x02" + bytes(pad) + b"\x00" + msg_bytes
    return pow(int.from_bytes(em, "big"), 65537, _TURING_RSA_N).to_bytes(size, "big")


class _JceWriter:
    def __init__(self):
        self.buf = bytearray()

    def head(self, tag, typ):
        if tag < 15:
            self.buf.append((tag << 4) | typ)
        else:
            self.buf.extend((0xF0 | typ, tag))

    def zero(self, tag):
        self.head(tag, 12)

    def byte(self, tag, val):
        if val == 0:
            self.zero(tag)
        else:
            self.head(tag, 0)
            self.buf.append(val & 0xFF)

    def short(self, tag, val):
        if -128 <= val <= 127:
            self.byte(tag, val)
        else:
            self.head(tag, 1)
            self.buf.extend(((val >> 8) & 0xFF, val & 0xFF))

    def int32(self, tag, val):
        if -32768 <= val <= 32767:
            self.short(tag, val)
        else:
            self.head(tag, 2)
            self.buf.extend(struct.pack(">I", val & MASK32))

    def int64(self, tag, val):
        if -2147483648 <= val <= 2147483647:
            self.int32(tag, val)
        else:
            self.head(tag, 3)
            self.buf.extend(struct.pack(">Q", val & MASK64))

    def string(self, tag, val):
        raw = val.encode("utf-8") if isinstance(val, str) else val
        if len(raw) <= 255:
            self.head(tag, 6)
            self.buf.append(len(raw))
        else:
            self.head(tag, 7)
            self.buf.extend(struct.pack(">I", len(raw)))
        self.buf.extend(raw)

    def map_int_str(self, tag, entries):
        self.head(tag, 8)
        self.int32(0, len(entries))
        for k, v in entries:
            self.int32(0, k)
            self.string(1, v)

    def struct(self, tag, fields_bytes):
        self.head(tag, 10)
        self.buf.extend(fields_bytes)
        self.head(0, 11)

    def finish(self):
        return bytes(self.buf)


class _DeviceProfile:
    PKG = "com.sgcc.wsgw.cn"
    CHANNEL = "10000191"
    BUILD_MARKER = "77F2B17A00A92C71"

    def __init__(self, seed_bytes, boot_ms, install_ms):
        self.seed = seed_bytes
        self.boot = int(boot_ms)
        self.install = int(install_ms)
        self._cache = {}

    def derive_bytes(self, label, size=32):
        ckey = (label, size)
        if ckey in self._cache:
            return self._cache[ckey]
        out = bytearray()
        ctr = 0
        prefix = f"wsgw-turing-profile-v1\x00{label}".encode()
        while len(out) < size:
            out.extend(hmac.new(self.seed, prefix + struct.pack(">I", ctr), hashlib.sha256).digest())
            ctr += 1
        res = bytes(out[:size])
        self._cache[ckey] = res
        return res

    def derive_hex(self, label, size=16):
        return self.derive_bytes(label, size).hex()

    def derive_int(self, label, lo, hi):
        val = int.from_bytes(self.derive_bytes(label, 8), "big")
        return lo + (val % (hi - lo + 1))

    def req_int(self, label, ts, lo, hi):
        return self.derive_int(f"request:{ts}:{label}", lo, hi)

    def derive_uuid(self, label):
        raw = bytearray(self.derive_bytes(label, 16))
        raw[6] = (raw[6] & 0x0F) | 0x40
        raw[8] = (raw[8] & 0x3F) | 0x80
        h = raw.hex()
        return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"

    def identity(self):
        return {
            "android_id": self.derive_hex("android-id", 8),
            "oaid": self.derive_uuid("oaid"),
            "brand": "google",
            "model": "sdk_gphone64_arm64",
            "package_name": self.PKG,
            "channel": self.CHANNEL,
        }

    def _timing(self, label, ts, ref):
        if ref <= 0:
            return 0
        radius = max(1, ref // 4)
        digits = len(str(ref))
        lo = 10 ** (digits - 1) if digits > 1 else 0
        hi = 10**digits - 1
        return self.req_int(f"timing:{label}", ts, max(lo, ref - radius), min(hi, ref + radius))

    def direct_perf(self, ts):
        java_s = ",".join(f"{f}_{self._timing(str(f), ts, _JAVA_PERF_REF[str(f)])}" for f in _JAVA_PERF_ORDER)
        native_s = ",".join(f"{f}_{self._timing(f'native-{f}', ts, _NATIVE_PERF_REF[f])}" for f in _NATIVE_PERF_ORDER)
        return f"{java_s},{native_s}"

    def native_map(self, cur):
        ident = self.identity()
        uid = self.derive_int("uid", 10000, 19999)
        ia = base64.urlsafe_b64encode(self.derive_bytes("install-a", 16)).decode("ascii")
        ib = base64.urlsafe_b64encode(self.derive_bytes("install-b", 16)).decode("ascii").rstrip("=") + "="
        ictx = f"1:1:{uid}:{self.install}:{ident['package_name']}::{self.derive_int('install-slot', 100000000, 999999999)}:app/~~{ia}/-{ib},"
        pe = []
        for idx, (sign, kind, owner_v, a, b, c, md) in enumerate(_PROC_TPL):
            ph = self.derive_int(f"process-hash-{idx}", 10**18, 9 * (10**18)) * sign
            owner = uid if owner_v is None else owner_v
            metric = self.req_int(f"process-metric-{idx}", cur, 10 ** (md - 1), 10**md - 1)
            pe.append(f"{ph}:{kind}:{owner}_{a}_{b}_{c}_{metric}")
        iid = self.derive_hex("interface-id", 3)
        net = (
            f"8,eth0;69699;3;fe80::5054:ff:fe{iid[:2]}:{iid[2:]};"
            f"fec0::5054:ff:fe{iid[:2]}:{iid[2:]};10.0.2.15,dummy0;65731;1;fe80::8c95:a4ff:fe59:322"
        )
        lat = self.req_int("collection-latency", cur, 8000, 16000)
        v = dict(_REF_NATIVE)
        v.update(
            {
                "16": ident["android_id"],
                "17": ictx,
                "26": self.derive_hex("native-device-id", 16),
                "34": f"C:1,T:{cur},LT:{lat}",
                "125": ",".join(pe),
                "126": str(self.boot),
                "129": net,
                "141": str(self.derive_int("native-property-141", 1000000, 9999999)),
                "146": "1,272494655,eth0,10.0.2.15,10.0.2.3",
                "148": ident["oaid"],
            }
        )
        return v

    def app_guid(self):
        alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        return "".join(alphabet[b % 62] for b in self.derive_bytes("app-guid", 60))

    def build_device_token(self, ts_ms):
        alnum = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
        nonce = "".join(secrets.choice(alnum) for _ in range(32))
        key_bytes = "".join(secrets.choice(alnum) for _ in range(16)).encode("ascii")

        code = -22056
        ident = self.identity()
        nm = self.native_map(ts_ms)
        nested = sorted(((int(k), str(v)) for k, v in nm.items()), key=lambda pair: pair[0])

        parts = [v for _, v in nested]
        st = ts_ms
        for _ in range((len(nested) + 3) // 4):
            st = ((st * 214013 + 2531011) >> 16) & 0x7FFF
            parts.append(format(st, "x"))
        digest_hex = format(turing_hash64("".join(parts), 0), "x")
        t10, t12 = f"01{digest_hex}", digest_hex

        uid = str(self.derive_int("uid", 10000, 19999))
        stages = "_".join(str(self.req_int(f"stage-{i}", ts_ms, 1000, 2200)) for i in range(3))
        proc = f"{ident['package_name']}:tools,{uid},untrusted_app,{uid},,init"

        inner = _JceWriter()
        inner.int64(0, ts_ms)
        meta = _JceWriter()
        meta.int32(0, 90)
        meta.string(1, "90")
        meta.string(2, self.BUILD_MARKER)
        meta.string(3, self.CHANNEL)
        meta.int32(4, 2)
        inner.struct(1, meta.finish())
        inner.map_int_str(2, nested)
        net = _JceWriter()
        net.string(0, "3.2.3,113")
        net.string(1, ident["package_name"])
        inner.struct(3, net.finish())
        inner.map_int_str(
            5,
            [
                (3, f"5_1_{code}_{stages}"),
                (8, "1"),
                (9, ""),
                (7, proc),
                (10, t10),
                (12, t12),
                (4, self.direct_perf(ts_ms)),
            ],
        )
        inner.map_int_str(6, [(2, "")])
        tail = _JceWriter()
        tail.string(0, "")
        tail.string(2, "")
        tail.int32(3, 0)
        tail.string(4, "")
        tail.string(5, "")
        inner.struct(8, tail.finish())

        outer = _JceWriter()
        outer.map_int_str(
            0,
            [(2, ident["model"]), (1, ident["brand"]), (3, ident["channel"]), (4, ident["package_name"])],
        )
        outer.int64(1, ts_ms)
        outer.int32(2, 1)
        outer.struct(4, inner.finish())
        outer.int32(5, code)
        outer.string(6, str(code))
        outer.string(7, nonce)
        m90 = outer.finish()

        comp = zlib.compress(b"\x02" + m90, level=0)
        cipher = xxtea_encrypt(comp, key_bytes)
        tok = "v3:" + base64.b64encode(b"\x01" + _turing_rsa_encrypt(key_bytes) + cipher).decode("ascii")
        return {"token": tok, "time": str(ts_ms)[:10], "ts": ts_ms}


def _java_hash(text):
    h = 0
    for ch in text:
        h = (31 * h + ord(ch)) & MASK32
    return h


def _hashmap_order(value):
    if isinstance(value, list):
        return [_hashmap_order(item) for item in value]
    if isinstance(value, dict):
        buckets = {}
        for k in value:
            h = _java_hash(k)
            h = (h ^ (h >> 16)) & MASK32
            buckets.setdefault(h & 15, []).append(k)
        ordered = {}
        for b in sorted(buckets):
            for k in buckets[b]:
                ordered[k] = _hashmap_order(value[k])
        return ordered
    return value


def sgcc_login_md5(params):
    chunks = []
    for k in sorted(params):
        serialized = json.dumps(_hashmap_order(params[k]), separators=(",", ":"), ensure_ascii=False)
        chunks.append(f"{k}{serialized}")
    return hashlib.md5("".join(chunks).encode("utf-8")).hexdigest()


def mask_phone(phone):
    if len(phone) >= 7:
        return f"{phone[:3]}****{phone[-4:]}"
    return phone or "未知账号"


class SgccStateStore:
    """将登录凭证、设备种子和短信 codeKey 持久化到本地 JSON 文件 (权限 0600)。"""

    def __init__(self, path=""):
        if path:
            self.path = path
        else:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            self.path = os.path.join(script_dir, ".ql_sgcc_state.json")

    @staticmethod
    def key_for(phone):
        return hashlib.sha256(phone.encode("utf-8")).hexdigest()[:24]

    def load_all(self):
        if not os.path.isfile(self.path):
            return {}
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def get_account(self, phone):
        entry = self.load_all().get(self.key_for(phone))
        return entry if isinstance(entry, dict) else {}

    def save_account(self, phone, account_state):
        data = self.load_all()
        data[self.key_for(phone)] = account_state
        tmp_path = f"{self.path}.tmp"
        try:
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.path)
            os.chmod(self.path, 0o600)
        except OSError as exc:
            print(f"保存网上国网状态文件失败: {type(exc).__name__}")


class SgccError(Exception):
    def __init__(self, code, message):
        super().__init__(message or str(code))
        self.code = str(code or "")


class SgccCheckIn:
    BASE_URL = "https://csc-service.sgcc.com.cn:28630/"
    SERVER_PUB = (
        "0409C10D38CF7B4E28097EAAA519E3157C9B4E72194CD13BD11932CE40ED5624"
        "AFEFF27F78893E4C4FC2029DA147AB6CEAE0CDC8E3A547EFCDC5AB91757FE1CA60"
    )
    CLIENT_PRIV = "50C4AF48DF75808050729977AA6BC127DC21A404755C660B94222F9D50FA4A75"
    CHECK_KEY = b"LNPO+ISJ+QeqNemFK+3OMUdexSn2i6pB"

    P_LOGIN = "emss-uia-center-front/member/c2/f01"
    P_SMS = "emss-uia-center-front/member/c1/f01"
    P_SIGN = "osg-omgmt1042/member/m1/0103514"
    P_GOLD = "osg-omgmt1042/member/c1/q104051"

    RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
    TIMEOUT = 25
    DEFAULT_RETRIES = 3

    def __init__(self, phone, password, *, sms="", proxy="", name="", max_retries=DEFAULT_RETRIES, state_store=None):
        digits = re.sub(r"\D", "", str(phone or ""))
        if len(digits) == 13 and digits.startswith("861"):
            digits = digits[2:]
        self.phone = digits
        self.password = str(password or "")
        self.sms = re.sub(r"\D", "", str(sms or ""))
        self.proxy = (proxy or "").strip()
        self.name = (name or "").strip()
        self.max_retries = max(0, int(max_retries))
        self.state_store = state_store or SgccStateStore((os.getenv("SGCC_STATE_FILE") or "").strip())
        self.state = self.state_store.get_account(self.phone) if self.phone else {}

        self.session = requests.Session()
        if self.proxy:
            self.session.proxies.update({"http": self.proxy, "https": self.proxy})

    def _save_state(self):
        if self.phone:
            self.state_store.save_account(self.phone, self.state)

    @staticmethod
    def _cn_now():
        dt = datetime.now(CN_TZ)
        return dt.strftime("%Y%m%d%H%M%S"), f"{dt.microsecond // 1000:03d}"

    @classmethod
    def _req_timestamp(cls):
        s14, ms = cls._cn_now()
        return s14 + ms + "".join(secrets.choice("0123456789") for _ in range(6))

    @classmethod
    def _app_guid_new(cls):
        alnum = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        s14, ms = cls._cn_now()
        suffix = 100 + secrets.randbelow(900)
        return "".join(secrets.choice(alnum) for _ in range(40)) + s14 + ms + str(suffix)

    def _ensure_device(self):
        dev = self.state.get("device") if isinstance(self.state.get("device"), dict) else None
        now_ms = int(time.time() * 1000)
        if not dev or not dev.get("seed"):
            boot = now_ms - 3600000 - secrets.randbelow(86400000 * 14 - 3600000)
            install = boot - 86400000 - secrets.randbelow(86400000 * 179)
            dev = {"seed": base64.b64encode(secrets.token_bytes(32)).decode("ascii"), "boot": boot, "install": install}
        prof = _DeviceProfile(base64.b64decode(dev["seed"]), dev["boot"], dev["install"])
        tok = dev.get("tok")
        if not isinstance(tok, dict) or now_ms - int(tok.get("ts") or 0) > 4 * 3600000:
            dev["tok"] = prof.build_device_token(now_ms)
            self.state["device"] = dev
            self._save_state()
        return {"tok": dev["tok"], "guid": prof.app_guid()}

    def _build_headers(self, sess=None, login_params=None):
        dev = self._ensure_device()
        s14, _ = self._cn_now()
        headers = {
            "Content-Type": "application/json; charset=UTF-8",
            "timeStamp": s14 if login_params is not None else self._req_timestamp(),
            "t": sess["token"] if sess else "",
            "userid": sess["userId"] if sess else "0",
            "AppGuid": dev["guid"],
            "AppGuidNew": self._app_guid_new(),
            "security": "android",
            "appcode": "WSGW-SG1001-APP",
            "datacenter": "99",
            "AccessMethod": "App",
            "deviceTokenTX": dev["tok"]["token"],
            "deviceTokenTXTime": dev["tok"]["time"],
            "province": (sess or {}).get("province", ""),
            "version": "3.2.3",
            "wsgwType": "android",
            "ip": "127.0.0.1",
            "os": "android",
            "User-Agent": "okhttp/3.14.9",
        }
        if login_params is not None:
            headers["md5"] = sgcc_login_md5(login_params)
        return headers

    @staticmethod
    def _format_error(exc, retries=0):
        suffix = f" (已重试 {retries} 次)" if retries > 0 else ""
        text = str(exc)
        if isinstance(exc, requests.exceptions.ProxyError):
            return f"代理连接失败{suffix}"
        if isinstance(exc, requests.exceptions.SSLError):
            return f"SSL/TLS 握手失败{suffix}"
        if isinstance(exc, requests.exceptions.Timeout):
            return f"请求超时{suffix}"
        if "RemoteDisconnected" in text or "Connection aborted" in text or "Connection reset" in text:
            return f"连接被远端关闭{suffix}"
        if isinstance(exc, requests.exceptions.ConnectionError):
            return f"网络连接失败{suffix}"
        return f"{type(exc).__name__}{suffix}"

    def _post_raw(self, url, headers, body_str):
        retryable = (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        )
        last_exc = None
        verify = resolve_tls_verify("SGCC_INSECURE_TLS")
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.post(
                    url,
                    headers=headers,
                    data=body_str.encode("utf-8"),
                    timeout=self.TIMEOUT,
                    verify=verify,
                    allow_redirects=False,
                )
                if resp.status_code in self.RETRY_STATUS_CODES and attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} HTTP {resp.status_code}，{delay}s 后重试"
                    )
                    self.session.close()
                    time.sleep(delay)
                    continue
                return resp, ""
            except retryable as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    delay = 2 ** (attempt + 1)
                    print(
                        f"[重试 {attempt + 1}/{self.max_retries}] {urlparse(url).path} "
                        f"{self._format_error(exc)}，{delay}s 后重试"
                    )
                    self.session.close()
                    time.sleep(delay)
                    continue
                return None, self._format_error(exc, self.max_retries)
        return None, self._format_error(last_exc, self.max_retries)

    def _call(self, path, payload, *, sess=None, login_params=None):
        key_hex = secrets.token_hex(16)
        ts = str(int(time.time() * 1000))
        payload_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        enc_data = sm4_encrypt_hex(payload_json, key_hex)
        skey = sm2_encrypt_key(key_hex, self.SERVER_PUB)
        envelope = {
            "data": enc_data,
            "sign": sm3_hex(skey + enc_data + ts),
            "skey": skey,
            "timestamp": ts,
        }
        resp, err = self._post_raw(
            self.BASE_URL + path,
            self._build_headers(sess=sess, login_params=login_params),
            json.dumps(envelope, separators=(",", ":"), ensure_ascii=False),
        )
        if err or resp is None:
            raise SgccError("net", f"网络错误 ({err})")
        try:
            outer = resp.json()
        except ValueError as exc:
            raise SgccError("net", f"网关返回非 JSON (HTTP {resp.status_code})") from exc

        if not outer.get("respKey") or not outer.get("encryptData"):
            raise SgccError(outer.get("code") or "net", str(outer.get("message") or "网关返回异常"))

        resp_key = sm2_decrypt_key(str(outer["respKey"]), self.CLIENT_PRIV).decode("utf-8")
        plain = sm4_decrypt_hex(str(outer["encryptData"]), resp_key).decode("utf-8")
        inner = json.loads(plain)

        data = inner.get("data") if isinstance(inner.get("data"), dict) else {}
        srv = data.get("srvrt") if isinstance(data.get("srvrt"), dict) else None
        code = (
            str(srv.get("resultCode") or "") if srv else str(inner.get("code") if inner.get("code") is not None else "")
        )
        msg = (srv.get("resultMessage") if srv else "") or inner.get("message") or ""
        if (srv and code != "0000") or (not srv and code != "1"):
            raise SgccError(code, str(msg))
        return data

    def _make_check_code(self):
        rand_num = int.from_bytes(secrets.token_bytes(8), "big") & ((1 << 63) - 1)
        raw = f"{self.phone}{int(time.time() * 1000)}".encode()
        return str(rand_num).zfill(24) + aes256_ecb_encrypt(raw, self.CHECK_KEY).hex()

    def _login(self, sms_code="", code_key=""):
        params = {
            "quInfo": {
                "code": sms_code or "",
                "codeKey": code_key or "",
                "account": self.phone,
                "password": hashlib.md5(self.password.encode("utf-8")).hexdigest(),
                "optSys": "Android",
                "pushId": "000000,000000",
                "addressCity": "",
                "addressProvince": "",
                "addressRegion": "",
            },
            "uscInfo": {
                "isEncrypt": "false",
                "devciceIp": "127.0.0.1",
                "devciceId": "000000",
                "tenant": "state_grid",
                "member": "2202",
                "optSys": "Android 13",
                "operatorType": "",
                "devciceName": "sdk_gphone64_arm64",
                "pushId": "000000,000000",
            },
            "checkCode": self._make_check_code(),
            "avalonValidCode": "",
        }
        data = self._call(self.P_LOGIN, params, login_params=params)
        biz = data.get("bizrt") if isinstance(data.get("bizrt"), dict) else {}
        if not biz.get("token"):
            raise SgccError("auth", "登录未返回凭证")
        ui = biz.get("userInfo")
        if isinstance(ui, list) and ui:
            ui = ui[0]
        if not isinstance(ui, dict):
            ui = {}
        life = int(biz.get("tokenExpireTime") or 1296000)
        sess = {
            "user": self.phone,
            "token": str(biz["token"]),
            "userId": str(ui.get("userId") or biz.get("userId") or "0"),
            "province": str(ui.get("addressProvince") or ""),
            "exp": int(time.time() * 1000) + life * 1000,
        }
        self.state["session"] = sess
        self.state.pop("sms_pending", None)
        self._save_state()
        return sess

    def _ensure_login(self, force=False):
        now_ms = int(time.time() * 1000)
        saved = self.state.get("session") if isinstance(self.state.get("session"), dict) else None
        if (
            not force
            and saved
            and saved.get("user") == self.phone
            and saved.get("token")
            and int(saved.get("exp") or 0) > now_ms + 3600000
        ):
            return saved, True

        pend = self.state.get("sms_pending") if isinstance(self.state.get("sms_pending"), dict) else None
        pend_ok = bool(pend and pend.get("user") == self.phone and now_ms - int(pend.get("ts") or 0) < 15 * 60000)
        if pend_ok and len(self.sms) == 6 and self.sms != pend.get("used"):
            pend["used"] = self.sms
            self.state["sms_pending"] = pend
            self._save_state()
            return self._login(self.sms, pend["codeKey"]), False

        try:
            return self._login(), False
        except SgccError as exc:
            if exc.code != "4006":
                raise
            if not pend_ok or now_ms - int(pend.get("ts") or 0) > 60000:
                sms_res = self._call(
                    self.P_SMS,
                    {
                        "uscInfo": {
                            "tenant": "state_grid",
                            "member": "2202",
                            "devciceId": "000000",
                            "devciceName": "sdk_gphone64_arm64",
                            "devciceIp": "127.0.0.1",
                        },
                        "quInfo": {
                            "voiceCodeFlag": False,
                            "account": self.phone,
                            "sendType": 0,
                            "businessType": "logindevice",
                        },
                    },
                )
                code_key = ((sms_res.get("bizrt") or {}).get("codeKey")) if isinstance(sms_res, dict) else ""
                if not code_key:
                    raise SgccError("sms", "新设备短信验证码发送失败") from exc
                self.state["sms_pending"] = {
                    "user": self.phone,
                    "codeKey": str(code_key),
                    "ts": now_ms,
                    "used": self.sms,
                }
                self._save_state()
            raise SgccError(
                "4006",
                f"新设备验证: 短信验证码已发送至 {mask_phone(self.phone)}，请在 15 分钟内填入 SGCC_SMS 后重新运行一次",
            ) from exc

    def _signin(self, sess):
        return self._call(
            self.P_SIGN,
            {"sourceAddr": "0101-1015", "timestamp": int(time.time() * 1000), "activityCode": "ACT20201212"},
            sess=sess,
        )

    def _query_gold(self, sess):
        try:
            d = self._call(self.P_GOLD, {}, sess=sess)
            if str(d.get("rtnCode")) == "1" and d.get("rtnData") not in (None, ""):
                return str(d["rtnData"])
        except Exception:
            pass
        return ""

    def run(self):
        if not self.phone or not self.password:
            return "签到结果: 缺少网上国网手机号或密码"

        rows = [("账号", self.name or mask_phone(self.phone))]
        try:
            sess, from_cache = self._ensure_login(force=False)
            try:
                res = self._signin(sess)
            except SgccError as exc:
                stale = exc.code in ("-200", "-201") or bool(re.search(r"RK0\d", str(exc)))
                if not stale or not from_cache:
                    raise
                sess, _ = self._ensure_login(force=True)
                res = self._signin(sess)
        except SgccError as exc:
            hint = " (请确认青龙对 sgcc.com.cn 走国内直连)" if re.search(r"RK0\d", str(exc)) else ""
            code_tag = f" [{exc.code}]" if exc.code and exc.code != "4006" else ""
            rows.append(("签到结果", f"{exc}{code_tag}{hint}"))
            return "\n".join(f"{k}: {v}" for k, v in rows)

        rtn_code = str(res.get("rtnCode") or "")
        rtn_data = res.get("rtnData")
        if rtn_code == "1":
            reward = f" (+{rtn_data} 签到金)" if rtn_data not in (None, "") else ""
            rows.append(("签到结果", f"签到成功{reward}"))
        elif rtn_code == "102007":
            rows.append(("签到结果", "今日已签到"))
        else:
            msg = str(res.get("rtnMessage") or "未知错误").strip()
            rows.append(("签到结果", f"签到失败 ({msg} [{rtn_code}])"))
            return "\n".join(f"{k}: {v}" for k, v in rows)

        gold = self._query_gold(sess)
        if gold:
            rows.append(("签到金余额", gold))
        return "\n".join(f"{k}: {v}" for k, v in rows)


def load_accounts():
    default_proxy = (os.getenv("SGCC_PROXY") or "").strip()
    default_sms = (os.getenv("SGCC_SMS") or "").strip()
    raw = (os.getenv("SGCC_ACCOUNT") or "").strip()
    if raw:
        if raw.startswith("[") or raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    parsed = [parsed]
                if isinstance(parsed, list):
                    accounts = []
                    for item in parsed:
                        if (
                            isinstance(item, dict)
                            and (item.get("phone") or item.get("username"))
                            and item.get("password")
                        ):
                            accounts.append(
                                {
                                    "phone": str(item.get("phone") or item.get("username")).strip(),
                                    "password": str(item["password"]),
                                    "sms": str(item.get("sms") or default_sms).strip(),
                                    "proxy": str(item.get("proxy") or default_proxy).strip(),
                                    "name": str(item.get("name") or "").strip(),
                                }
                            )
                    return accounts
            except json.JSONDecodeError:
                pass

        multi_entry_re = re.compile(r"&(?=\s*(?:\+?86)?1\d{10}#)")
        accounts = []
        for raw_line in raw.splitlines():
            line = raw_line.strip("\r\n")
            if not line.strip():
                continue
            for raw_entry in multi_entry_re.split(line):
                entry = raw_entry.strip("\r\n")
                if "#" not in entry:
                    continue
                phone, pwd = entry.split("#", 1)
                if phone.strip() and pwd:
                    accounts.append(
                        {
                            "phone": phone.strip(),
                            "password": pwd,
                            "sms": default_sms,
                            "proxy": default_proxy,
                            "name": "",
                        }
                    )
        return accounts

    phone_env = (os.getenv("SGCC_PHONE") or "").strip()
    pass_env = (os.getenv("SGCC_PASSWORD") or "").strip("\r\n")
    if phone_env and pass_env:
        return [{"phone": phone_env, "password": pass_env, "sms": default_sms, "proxy": default_proxy, "name": ""}]
    return []


def main():
    title = (os.getenv("SGCC_NOTIFY_TITLE") or "网上国网每日签到").strip()
    try:
        max_retries = max(0, int((os.getenv("SGCC_RETRY") or str(SgccCheckIn.DEFAULT_RETRIES)).strip()))
    except ValueError:
        max_retries = SgccCheckIn.DEFAULT_RETRIES

    accounts = load_accounts()
    if not accounts:
        msg = "未检测到 SGCC_ACCOUNT (格式: 手机号#密码) 或 SGCC_PHONE/SGCC_PASSWORD 环境变量。"
        print(msg)
        send_notification(title, msg)
        return

    store = SgccStateStore((os.getenv("SGCC_STATE_FILE") or "").strip())
    sections = []
    for idx, acc in enumerate(accounts, start=1):
        checker = SgccCheckIn(
            phone=acc["phone"],
            password=acc["password"],
            sms=acc.get("sms", ""),
            proxy=acc.get("proxy", ""),
            name=acc.get("name", ""),
            max_retries=max_retries,
            state_store=store,
        )
        result = checker.run()
        header = f"【账号 {idx}】\n" if len(accounts) > 1 else ""
        sections.append(f"{header}{result}")

    summary = "\n\n".join(sections)
    print(summary)
    send_notification(title, summary)


if __name__ == "__main__":
    main()

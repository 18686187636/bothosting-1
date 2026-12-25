#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os, re, sys, time, random, shutil, requests, subprocess, ctypes, json
from seleniumbase import SB

# Windows 控制台默认 cp1252/GBK, 输出中文/emoji 会 UnicodeEncodeError; 强制 UTF-8
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# 环境变量配置(可以直接私库在双引号里填写)
EMAIL         = os.environ.get("EMAIL") or "wxxuux@gmail.com"
PASSWORD      = os.environ.get("PASSWORD") or "Lkwn36257@"
TG_CHAT_ID    = os.environ.get("TG_CHAT_ID") or "6018078561"
TG_BOT_TOKEN  = os.environ.get("TG_BOT_TOKEN") or "7535846002:AAF-b51hzSRufs1UGt6o-9hZEvVB5wwMJOM"

BASE_URL = "https://bot-hosting.net"

if not (EMAIL and PASSWORD):
    print("ℹ️ 未配置 EMAIL 和 PASSWORD,脚本终止。")
    sys.exit(1)


# 发送tg通知
def send_telegram_message(message: str):
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("⚠️ Telegram 未配置，跳过通知")
        return
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    try:
        requests.post(url, json={"chat_id": TG_CHAT_ID, "text": message}, timeout=10)
        print("✅ Telegram 通知已发送")
    except Exception as e:
        print(f"❌ Telegram 发送失败: {e}")


# 通知格式
def format_notification(status: str, extra: str = "", error: str = "", expiry_date: str = "") -> str:
    local_time = time.gmtime(time.time() + 8 * 3600)
    now = time.strftime("%Y-%m-%d %H:%M:%S", local_time)
    if '@' in EMAIL:
        name, domain = EMAIL.split('@', 1)
        if len(name) > 4:
            masked_email = f"{name[:2]}****{name[-2:]}@{domain}"
        else:
            masked_email = f"{name}@{domain}"
    else:
        masked_email = EMAIL[:2] + '****'

    lines = [
        "🇫🇮 Bot-hosting 续期通知",
        "",
        f"{status}",
        f"👤 登录账户: {masked_email}",
    ]
    if expiry_date:
        lines.append(f"📅 到期时间: {expiry_date}")
    if extra:
        lines.append(extra)
    if error:
        lines.append(f"⚠️ 错误信息: {error}")
    lines.append(f"⏱️ 登录时间: {now}")
    return "\n".join(lines)


# ---------- 基础工具 ----------
def js(sb, script, default=None, errors=None):
    """执行注入 JS; execute_script 失败时退回 sb.cdp.evaluate。"""
    try:
        result = sb.execute_script(script)
        return default if result is None else result
    except Exception as e:
        if errors is not None:
            errors.append(f"execute_script: {type(e).__name__}: {e}")
        try:
            result = sb.cdp.evaluate("(function(){ " + script + " })()")
            return default if result is None else result
        except Exception as e2:
            if errors is not None:
                errors.append(f"cdp.evaluate: {type(e2).__name__}: {e2}")
            return default


# Turnstile 定位失败时的现场诊断快照
def diag_turnstile_dom(sb, errors=None):
    snap = js(sb, """
        var out = [];
        var ifr = document.querySelectorAll('iframe');
        out.push('top-doc iframes: ' + ifr.length);
        for (var i = 0; i < ifr.length; i++) {
            var r = ifr[i].getBoundingClientRect();
            out.push('iframe w=' + Math.round(r.width) + ' h=' + Math.round(r.height) + ' src=' + (ifr[i].src || '').slice(0, 90));
        }
        var ts = document.querySelectorAll('[class*="turnstile"], [id*="turnstile"], input[name="cf-turnstile-response"]');
        out.push('turnstile-ish elements: ' + ts.length);
        for (var j = 0; j < ts.length; j++) {
            var rr = ts[j].getBoundingClientRect();
            var cls = (typeof ts[j].className === 'string') ? ts[j].className : (ts[j].getAttribute('class') || '');
            out.push(' - ' + ts[j].tagName + ' class=' + cls + ' w=' + Math.round(rr.width) + ' h=' + Math.round(rr.height));
        }
        out.push('window.turnstile=' + (typeof window.turnstile) + ' readyState=' + document.readyState);
        return out.join('\\n');
    """, "")
    for line in str(snap).splitlines():
        print("   [diag] " + line)
    if errors:
        for err in errors:
            print("   [diag][exec-error] " + str(err)[:200])


# ---------- 桌面视口保证 ----------
def ensure_desktop_viewport(sb) -> bool:
    """
    最大化窗口并尝试设置为 1280x900。
    若物理屏幕较小导致 innerWidth 仍 < 1050, 用 CDP 强制桌面视口,
    以触发网站的 lg/desktop 断点, 让 Renew free plan 按钮显示出来。
    """
    try:
        sb.driver.maximize_window()
    except Exception:
        pass
    try:
        sb.set_window_size(1280, 900)
    except Exception:
        pass
    time.sleep(0.5)

    try:
        w = int(js(sb, "return window.innerWidth || 0;", 0) or 0)
    except Exception:
        w = 0

    if w < 1050:
        try:
            sb.driver.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {
                "width": 1280,
                "height": 900,
                "deviceScaleFactor": 1,
                "mobile": False
            })
            print("🖥️ 已通过 CDP 强制桌面视口 1280x900")
            return True
        except Exception as e:
            print(f"⚠️ 强制桌面视口失败: {e}")
    return False


# ---------- 遮挡层清理: 隐私弹窗 + 底部横幅广告 ----------
DISMISS_OVERLAYS_JS = """
function closePrivacyPopup() {
    var log = [];
    var all = document.querySelectorAll('div, section, aside, dialog, [role="dialog"]');
    var hit = null;
    for (var i = 0; i < all.length; i++) {
        var el = all[i];
        var t = (el.innerText || el.textContent || '');
        if (t.indexOf('How your data is used') !== -1 ||
            t.indexOf('Your privacy preferences') !== -1 ||
            (t.indexOf('privacy settings') !== -1 && t.indexOf('partner list') !== -1)) {
            var r = el.getBoundingClientRect();
            if (r.width > 50 && r.height > 30 && r.width < window.innerWidth * 0.92) {
                if (!hit || (r.width * r.height < hit.getBoundingClientRect().width * hit.getBoundingClientRect().height)) {
                    hit = el;
                }
            }
        }
    }
    if (!hit) return 'none';

    var cands = hit.querySelectorAll('button, [role="button"], a, span, svg, div, i');
    var closeBtn = null;
    for (var j = 0; j < cands.length; j++) {
        var b = cands[j];
        var al = (b.getAttribute('aria-label') || '').toLowerCase();
        var title = (b.getAttribute('title') || '').toLowerCase();
        var txt = (b.innerText || b.textContent || '').trim();
        var cls = (typeof b.className === 'string' ? b.className : '');
        var br = b.getBoundingClientRect();
        if (br.width <= 0 || br.height <= 0) continue;
        if (al.indexOf('close') !== -1 || title.indexOf('close') !== -1 ||
            txt === '×' || txt === '✕' || txt === '✖' || txt === 'X' || txt === 'x' ||
            /(^|\\s|-)close(\\s|$|-)/i.test(cls)) {
            closeBtn = b;
            break;
        }
    }
    if (closeBtn) {
        try { closeBtn.click(); log.push('btn_clicked'); } catch (e) {}
    }

    var cur = hit;
    for (var k = 0; k < 10 && cur; k++) {
        var cs = window.getComputedStyle(cur);
        var cr = cur.getBoundingClientRect();
        if (cs.position === 'fixed' || cs.position === 'absolute' ||
            (cr.width >= window.innerWidth * 0.3 && cr.height >= 80)) {
            try {
                cur.style.setProperty('display', 'none', 'important');
                cur.style.setProperty('visibility', 'hidden', 'important');
                cur.style.setProperty('pointer-events', 'none', 'important');
            } catch (e) {}
            log.push('container_hidden');
            break;
        }
        cur = cur.parentElement;
    }
    return log.join(',');
}

function hideBottomAds() {
    var log = [];
    var ifr = document.querySelectorAll('iframe');
    for (var i = 0; i < ifr.length; i++) {
        var f = ifr[i];
        var src = f.src || '';
        if (src.indexOf('challenges.cloudflare.com') !== -1) continue;
        if (src.indexOf('googlesyndication') !== -1 ||
            src.indexOf('doubleclick') !== -1 ||
            src.indexOf('pagead') !== -1 ||
            src.indexOf('adservice') !== -1) {
            try {
                f.style.setProperty('display', 'none', 'important');
                f.style.setProperty('pointer-events', 'none', 'important');
            } catch (e) {}
            var p = f;
            for (var d = 0; d < 6 && p; d++) {
                if (p !== f && (p.innerText || '').indexOf('Renew free plan') !== -1) break;
                var pr = p.getBoundingClientRect();
                var pcs = window.getComputedStyle(p);
                if (pcs.position === 'fixed' || pcs.position === 'sticky' ||
                    (pr.bottom >= window.innerHeight - 60 && pr.height >= 40)) {
                    try {
                        p.style.setProperty('display', 'none', 'important');
                        p.style.setProperty('visibility', 'hidden', 'important');
                        p.style.setProperty('pointer-events', 'none', 'important');
                    } catch (e) {}
                    log.push('ad_fixed_hidden');
                    break;
                }
                p = p.parentElement;
            }
        }
    }

    var ins = document.querySelectorAll('ins.adsbygoogle, [id^="google_ads_iframe"], [id*="div-gpt-ad"]');
    for (var m = 0; m < ins.length; m++) {
        try {
            ins[m].style.setProperty('display', 'none', 'important');
            ins[m].style.setProperty('pointer-events', 'none', 'important');
        } catch (e) {}
        log.push('ins_hidden');
    }

    var elems = document.querySelectorAll('div, section, aside, footer');
    for (var k = 0; k < elems.length; k++) {
        var el = elems[k];
        if (el.closest && el.closest('div[role="dialog"]')) continue;
        if ((el.innerText || '').indexOf('Renew free plan') !== -1) continue;
        var rect = el.getBoundingClientRect();
        if (rect.height < 35 || rect.width < 100) continue;
        var cs = window.getComputedStyle(el);
        var isBottomFixed = (cs.position === 'fixed' || cs.position === 'sticky') &&
                            rect.bottom >= window.innerHeight - 80;
        if (!isBottomFixed) continue;

        var tx = (el.innerText || '').replace(/\\s+/g, ' ');
        if (tx.indexOf('Renew your Free plan') !== -1 ||
            tx.indexOf('Renew for') !== -1 ||
            tx.indexOf('Renew free plan') !== -1) {
            continue;
        }
        var looksLikeAd = (tx.indexOf('Valentine') !== -1 ||
                           tx.indexOf('Senior Singles') !== -1 ||
                           tx.indexOf('Dating for') !== -1 ||
                           tx.indexOf('Sponsored') !== -1 ||
                           /\\bOpen\\s*>/.test(tx)) && tx.length < 600;
        if (looksLikeAd) {
            try {
                el.style.setProperty('display', 'none', 'important');
                el.style.setProperty('visibility', 'hidden', 'important');
                el.style.setProperty('pointer-events', 'none', 'important');
            } catch (e) {}
            log.push('banner_hidden');
            var par = el.parentElement;
            if (par && !(par.closest && par.closest('div[role="dialog"]'))) {
                try {
                    par.style.setProperty('display', 'none', 'important');
                    par.style.setProperty('pointer-events', 'none', 'important');
                } catch (e) {}
            }
        }
    }
    return log.join(',') || 'none';
}

var r1 = closePrivacyPopup();
var r2 = hideBottomAds();
return JSON.stringify({privacy: r1, ads: r2});
"""


def dismiss_overlays(sb) -> bool:
    """关闭 'How your data is used' 隐私弹窗并隐藏底部横幅广告。"""
    try:
        res = js(sb, DISMISS_OVERLAYS_JS, '{"privacy":"none","ads":"none"}')
        res_str = str(res)
        if '"privacy":"none"' not in res_str or '"ads":"none"' not in res_str:
            print(f"🧹 已清理遮挡层: {res_str}")
            return True
        return False
    except Exception as e:
        print(f"⚠️ 清理遮挡层失败: {e}")
        return False


# ---------- Turnstile 逻辑 ----------
TURNSTILE_TOKEN_JS = """
try { if (window.turnstile && window.turnstile.getResponse) {
        var t = window.turnstile.getResponse(); if (t) return t; } } catch (e) {}
var el = document.querySelector('input[name="cf-turnstile-response"]');
return el ? (el.value || '') : '';
"""

TURNSTILE_EXISTS_JS = """
return document.querySelector(
    'input[name="cf-turnstile-response"], iframe[src*="challenges.cloudflare.com"], .cf-turnstile'
) !== null;
"""

TS_COORDS_JS = """
function findWidget(root) {
    var els = root.querySelectorAll(
        'iframe[src*="challenges.cloudflare.com"], .cf-turnstile, [id*="cf-chl"]');
    for (var i = 0; i < els.length; i++) {
        var r = els[i].getBoundingClientRect();
        if (r.width > 50 && r.height > 20) return els[i];
    }
    var all = root.querySelectorAll('*');
    for (var j = 0; j < all.length; j++) {
        if (all[j].shadowRoot) {
            var f = findWidget(all[j].shadowRoot);
            if (f) return f;
        }
    }
    return null;
}
function boxFromTokenInput() {
    var el = document.querySelector('input[name="cf-turnstile-response"]');
    var cur = el ? el.parentElement : null;
    for (var k = 0; k < 6 && cur; k++) {
        var r = cur.getBoundingClientRect();
        if (r.width > 100 && r.width < 600 && r.height > 30 && r.height < 140) return cur;
        cur = cur.parentElement;
    }
    return null;
}
var hit = findWidget(document) || boxFromTokenInput();
if (!hit) return null;
var hr = hit.getBoundingClientRect();
if (hr.y < 0 || hr.y + hr.height > window.innerHeight) {
    try { hit.scrollIntoView({block: "center"}); } catch (e) {}
    hr = hit.getBoundingClientRect();
}
return {cx: Math.round(hr.x + %d), cy: Math.round(hr.y + hr.height / 2)};
"""

TURNSTILE_STATE_JS = """
function findWidget(root) {
    var els = root.querySelectorAll(
        'iframe[src*="challenges.cloudflare.com"], .cf-turnstile, [id*="cf-chl"]');
    for (var i = 0; i < els.length; i++) {
        var r = els[i].getBoundingClientRect();
        if (r.width > 50 && r.height > 20) return els[i];
    }
    var all = root.querySelectorAll('*');
    for (var j = 0; j < all.length; j++) {
        if (all[j].shadowRoot) {
            var f = findWidget(all[j].shadowRoot);
            if (f) return f;
        }
    }
    return null;
}
var w = findWidget(document);
var ifr = null, ifrSrc = '';
if (w && w.tagName === 'IFRAME') {
    var wr = w.getBoundingClientRect();
    ifr = {x: Math.round(wr.x), y: Math.round(wr.y), w: Math.round(wr.width), h: Math.round(wr.height)};
    ifrSrc = (w.src || '').slice(0, 90);
}
var inp = document.querySelector('input[name="cf-turnstile-response"]');
var box = inp && inp.parentElement ? inp.parentElement.firstElementChild : null;
var allIfr = document.querySelectorAll('iframe').length;
var tok = '';
try { if (window.turnstile && window.turnstile.getResponse) tok = window.turnstile.getResponse() || ''; } catch (e) {}
if (!tok && inp) tok = inp.value || '';
var wrapRect = null;
if (inp && inp.parentElement) {
    var wr = inp.parentElement.getBoundingClientRect();
    wrapRect = {x: Math.round(wr.x), y: Math.round(wr.y), w: Math.round(wr.width), h: Math.round(wr.height)};
}
var env = {};
try {
    env.tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    env.wd = navigator.webdriver;
    env.lang = navigator.language;
    env.focus = document.hasFocus();
    env.vis = document.visibilityState;
    var c = document.createElement('canvas');
    var g = c.getContext('webgl') || c.getContext('experimental-webgl');
    if (g) {
        var d = g.getExtension('WEBGL_debug_renderer_info');
        env.gl = d ? g.getParameter(d.UNMASKED_RENDERER_WEBGL) : 'webgl';
    } else { env.gl = 'none'; }
} catch (e) { env.err = String(e); }
return {iframe: ifr, iframeSrc: ifrSrc, iframes: allIfr,
        box: box ? [box.offsetWidth, box.offsetHeight, box.innerHTML.length] : null,
        present: !!inp, wrapRect: wrapRect,
        token: tok.length, ts: typeof window.turnstile,
        env: env,
        win: [window.screenX, window.screenY, window.outerHeight, window.innerHeight, window.devicePixelRatio]};
"""


def _cdp_turnstile_iframes(sb):
    """用 CDP 穿透 closed shadow root 找 Turnstile iframe (JS 看不到 closed shadow)。"""
    try:
        doc = sb.driver.execute_cdp_cmd("DOM.getDocument", {"depth": -1, "pierce": True})
    except Exception:
        return None
    out = []

    def walk(n):
        if n.get("nodeName") == "IFRAME":
            attrs = n.get("attributes") or []
            src = ""
            for i in range(0, len(attrs) - 1, 2):
                if attrs[i] == "src":
                    src = attrs[i + 1]
            if "cloudflare" in src or "challenge" in src:
                box = None
                try:
                    m = sb.driver.execute_cdp_cmd(
                        "DOM.getBoxModel", {"nodeId": n.get("nodeId")})["model"]["border"]
                    box = [round(m[0]), round(m[1]), round(m[2] - m[0]), round(m[5] - m[1])]
                except Exception:
                    pass
                out.append({"src": src[:110], "box": box,
                            "hasDoc": bool(n.get("contentDocument"))})
        for c in (n.get("children") or []):
            walk(c)
        for c in (n.get("shadowRoots") or []):
            walk(c)

    walk(doc.get("root", {}))
    return out


def _cdp_turnstile_box(sb):
    """返回 Turnstile iframe 的视口 CSS 坐标 [x, y, w, h]。"""
    frames = _cdp_turnstile_iframes(sb)
    if not frames:
        return None
    for f in frames:
        if f.get("box"):
            return f["box"]
    return None


# ---------------- defaults ----------------
FIRST_WAIT = 8.0
CLICK_RETRY = 10.0
CLICK_JITTER = 3.0
XPAD = 30


def apply_timezone(sb, tz="Asia/Tokyo") -> None:
    try:
        sb.driver.execute_cdp_cmd("Emulation.setTimezoneOverride", {"timezoneId": tz})
    except Exception:
        pass


# 广告插页 (google_vignette) 检测/关闭
_AD_VIGNETTE_FIND_JS = """
function findCloseBtn() {
    var best = null, bestArea = 1e12;
    var els = document.querySelectorAll('div, span, button, a, [role="button"]');
    for (var i = 0; i < els.length; i++) {
        var e = els[i];
        if ((e.textContent || '').trim() === 'Close') {
            var r = e.getBoundingClientRect();
            if (r.width > 0 && r.height > 0 && r.top < 120) {
                var area = r.width * r.height;
                if (area < bestArea) { bestArea = area; best = e; }
            }
        }
    }
    return best;
}
"""

AD_VIGNETTE_DETECT_JS = _AD_VIGNETTE_FIND_JS + """
var href = location.href || '';
if (href.indexOf('google_vignette') >= 0) return true;
return findCloseBtn() !== null;
"""

AD_VIGNETTE_CLOSE_JS = _AD_VIGNETTE_FIND_JS + """
var btn = findCloseBtn();
if (btn) { btn.click(); return true; }
return false;
"""

AD_VIGNETTE_BIG_IFRAME_JS = """
var ifr = document.querySelectorAll('iframe');
for (var i = 0; i < ifr.length; i++) {
    var s = (ifr[i].src || '');
    if (s.indexOf('challenges.cloudflare.com') >= 0) continue;
    var r = ifr[i].getBoundingClientRect();
    if (r.width >= window.innerWidth * 0.6 && r.height >= window.innerHeight * 0.6) return true;
}
return false;
"""


def is_ad_vignette(sb) -> bool:
    try:
        if js(sb, AD_VIGNETTE_DETECT_JS, False):
            return True
    except Exception:
        pass
    try:
        return bool(js(sb, AD_VIGNETTE_BIG_IFRAME_JS, False))
    except Exception:
        return False


def _close_ad_in_iframes(sb) -> bool:
    try:
        frames = sb.find_elements("iframe")
    except Exception:
        return False
    xpaths = [
        '//*[normalize-space(.)="Close"]',
        '//*[@aria-label="Close"]',
        '//*[normalize-space(.)="Done"]',
    ]
    for f in frames:
        try:
            sb.switch_to_frame(f)
        except Exception:
            try:
                sb.switch_to_default_content()
            except Exception:
                pass
            continue
        clicked = False
        for xp in xpaths:
            try:
                els = sb.find_elements(xp, by="xpath")
            except Exception:
                els = []
            for el in els:
                try:
                    if el.is_displayed():
                        el.click()
                        clicked = True
                        break
                except Exception:
                    pass
            if clicked:
                break
        try:
            sb.switch_to_default_content()
        except Exception:
            pass
        if clicked:
            return True
    return False


def close_ad_vignette(sb) -> bool:
    try:
        if js(sb, AD_VIGNETTE_CLOSE_JS, False):
            return True
    except Exception:
        pass
    return _close_ad_in_iframes(sb)


def wait_turnstile_present(sb, timeout=12, interval=1.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if js(sb, TURNSTILE_EXISTS_JS, False):
            return True
        time.sleep(interval)
    return False


def turnstile_token(sb) -> str:
    token = js(sb, TURNSTILE_TOKEN_JS, "")
    return token if isinstance(token, str) else ""


def _activate_window():
    if os.name == "nt" or not shutil.which("xdotool"):
        return
    for cls in ["chrome", "chromium", "Chromium", "Chrome", "google-chrome"]:
        try:
            r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", cls],
                               capture_output=True, text=True, timeout=3)
            wids = [w for w in r.stdout.strip().split("\n") if w.strip()]
            if wids:
                subprocess.run(["xdotool", "windowactivate", "--sync", wids[0]],
                               timeout=3, stderr=subprocess.DEVNULL)
                time.sleep(0.2)
                return
        except Exception:
            pass
    try:
        subprocess.run(["xdotool", "getactivewindow", "windowactivate"],
                       timeout=3, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _windows_mouse_click(x: int, y: int, trajectory: bool = True) -> bool:
    try:
        user32 = ctypes.windll.user32
        if trajectory:
            sx = x - random.randint(50, 120)
            sy = y - random.randint(30, 90)
            user32.SetCursorPos(int(sx), int(sy))
            time.sleep(random.uniform(0.08, 0.25))
            steps = random.randint(6, 12)
            for i in range(1, steps + 1):
                t = i / steps
                mx = int(sx + (x - sx) * t + random.uniform(-2, 2))
                my = int(sy + (y - sy) * t + random.uniform(-2, 2))
                user32.SetCursorPos(mx, my)
                time.sleep(random.uniform(0.008, 0.025))
            time.sleep(random.uniform(0.05, 0.15))
        else:
            user32.SetCursorPos(int(x), int(y))
            time.sleep(0.08)
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        time.sleep(random.uniform(0.04, 0.09))
        user32.mouse_event(0x0004, 0, 0, 0, 0)
        return True
    except Exception:
        return False


def _os_click(x: int, y: int, trajectory: bool = True) -> bool:
    if os.name == "nt":
        return _windows_mouse_click(x, y, trajectory=trajectory)
    if not shutil.which("xdotool"):
        return False
    _activate_window()
    try:
        subprocess.run(["xdotool", "mousemove", "--sync", str(int(x)), str(int(y))],
                       timeout=3, stderr=subprocess.DEVNULL)
        time.sleep(0.15)
        r = subprocess.run(["xdotool", "click", "1"], timeout=2, stderr=subprocess.DEVNULL)
        return r.returncode == 0
    except Exception:
        try:
            return os.system(f"xdotool mousemove {int(x)} {int(y)} click 1 2>/dev/null") == 0
        except Exception:
            return False


def _cdp_mouse_click(sb, cx: int, cy: int) -> bool:
    """当视口坐标超出物理屏幕时使用 CDP 鼠标事件点击。"""
    try:
        sb.driver.execute_cdp_cmd("Input.dispatchMouseEvent", {
            "type": "mouseMoved", "x": int(cx), "y": int(cy)
        })
        time.sleep(random.uniform(0.05, 0.12))
        sb.driver.execute_cdp_cmd("Input.dispatchMouseEvent", {
            "type": "mousePressed", "x": int(cx), "y": int(cy),
            "button": "left", "clickCount": 1
        })
        time.sleep(random.uniform(0.04, 0.09))
        sb.driver.execute_cdp_cmd("Input.dispatchMouseEvent", {
            "type": "mouseReleased", "x": int(cx), "y": int(cy),
            "button": "left", "clickCount": 1
        })
        return True
    except Exception as e:
        print(f"⚠️ CDP 鼠标点击失败: {e}")
        return False


def _point_occluded(sb, cx, cy) -> bool:
    script = f"""
    var el = document.elementFromPoint({int(cx)}, {int(cy)});
    if (!el) return 'none';
    var tag = (el.tagName || '').toUpperCase();
    if (tag === 'IFRAME' && ((el.src || '').indexOf('cloudflare') !== -1 ||
                             (el.src || '').indexOf('challenge') !== -1)) {{
        return 'ok_iframe';
    }}
    if (el.closest && (el.closest('.cf-turnstile') ||
                       el.closest('[id*="cf-chl"]') ||
                       el.closest('iframe[src*="challenges.cloudflare.com"]'))) {{
        return 'ok_wrap';
    }}
    var cur = el;
    for (var i = 0; i < 10 && cur; i++) {{
        var t = (cur.innerText || cur.textContent || '');
        if (t.indexOf('How your data is used') !== -1 ||
            t.indexOf('Your privacy preferences') !== -1 ||
            t.indexOf('Senior Singles') !== -1 ||
            t.indexOf('Valentine') !== -1 ||
            /\\bOpen\\s*>/.test(t)) {{
            return 'blocked:' + tag + ':' + (cur.className || '');
        }}
        cur = cur.parentElement;
    }}
    return 'ok_other:' + tag + '#' + (el.id || '') + '.' + (typeof el.className === 'string' ? el.className.slice(0, 60) : '');
    """
    res = str(js(sb, script, "unknown"))
    if res.startswith("blocked:"):
        print(f"⚠️ 检测到点击坐标被遮挡: {res}")
        return True
    return False


def _click_turnstile(sb, locate_timeout=10, xpad=XPAD) -> bool:
    box = None
    deadline = time.time() + locate_timeout
    while time.time() < deadline:
        box = _cdp_turnstile_box(sb)
        if box:
            break
        time.sleep(1)

    if box:
        x, y, w, h = box
        cx = int(x + xpad)
        cy = int(y + h / 2)
        print(f"🔎 CDP 定位 Turnstile iframe: {box} -> 点击点 ({cx}, {cy})")
    else:
        coords = js(sb, TS_COORDS_JS % xpad, None)
        if not coords:
            print("⚠️ 无法定位 Turnstile 坐标, 打印现场诊断:")
            diag_turnstile_dom(sb)
            return False
        cx, cy = int(coords["cx"]), int(coords["cy"])

    dismiss_overlays(sb)
    time.sleep(0.8)

    if _point_occluded(sb, cx, cy):
        print("🔄 坐标仍被遮挡, 再次清理弹窗并重新计算坐标...")
        dismiss_overlays(sb)
        time.sleep(1.2)
        box = _cdp_turnstile_box(sb)
        if box:
            cx = int(box[0] + xpad)
            cy = int(box[1] + box[3] / 2)
            print(f"🔎 重新定位点击点: ({cx}, {cy})")

    try:
        wi = js(sb, "return '' + (window.screenX || 0) + '|' + (window.screenY || 0) + '|' +"
                    " window.outerHeight + '|' + window.innerHeight + '|' +"
                    " (window.devicePixelRatio || 1) + '|' + window.screen.width + '|' + window.screen.height + '|' +"
                    " window.innerWidth;", "")
        parts = str(wi).split("|")
        sx, sy = int(parts[0] or 0), int(parts[1] or 0)
        bar = int(parts[2] or 800) - int(parts[3] or 768)
        dpr = float(parts[4] or 1) or 1.0
        sw, sh = int(parts[5] or 1920), int(parts[6] or 1080)
        iw = int(parts[7] or 0)

        ax = int(cx) + sx
        ay = int(cy) + sy + bar

        if iw > sw or ax >= sw or ay >= sh or ax < 0 or ay < 0:
            print(f"🖱️ 坐标超出物理屏幕，改用 CDP 鼠标点击 ({cx}, {cy}) [inner={iw}, screen={sw}x{sh}]")
            _cdp_mouse_click(sb, cx, cy)
        else:
            print(f"🖱️ 底层轨迹点击 Turnstile ({ax}, {ay}) [dpr={dpr}]")
            _os_click(ax, ay, trajectory=True)
        time.sleep(3)
        return True
    except Exception as e:
        print(f"⚠️ 底层点击失败: {e}")
        return False


def click_turnstile(sb, tier=0, locate_timeout=10, xpad=XPAD) -> bool:
    drv = getattr(sb, "driver", None)
    cdp = getattr(sb, "cdp", None)

    if tier == 0:
        if _click_turnstile(sb, locate_timeout=locate_timeout, xpad=xpad):
            return True
        return False

    if tier == 1:
        if drv is not None and hasattr(drv, "uc_gui_click_captcha"):
            try:
                dismiss_overlays(sb)
                time.sleep(0.5)
                print("🖱️ 调用 driver.uc_gui_click_captcha() ...")
                drv.uc_gui_click_captcha()
                return True
            except Exception as e:
                print(f"⚠️ uc_gui_click_captcha 出错: {e}")
        return False

    if tier == 2:
        if cdp is not None and hasattr(cdp, "solve_captcha"):
            try:
                dismiss_overlays(sb)
                time.sleep(0.5)
                print("🖱️ 调用 sb.cdp.solve_captcha() ...")
                cdp.solve_captcha()
                return True
            except Exception as e:
                print(f"⚠️ solve_captcha 出错: {e}")
        return False

    if tier == 3:
        if cdp is not None and hasattr(cdp, "click_captcha"):
            try:
                dismiss_overlays(sb)
                time.sleep(0.5)
                print("🖱️ 调用 sb.cdp.click_captcha() ...")
                cdp.click_captcha()
                return True
            except Exception as e:
                print(f"⚠️ click_captcha 出错: {e}")
        return False
    return False


def solve_turnstile(sb, timeout=150, tag="Turnstile", first_wait=FIRST_WAIT,
                    click_retry=CLICK_RETRY, click_jitter=CLICK_JITTER, xpad=XPAD) -> bool:
    if turnstile_token(sb):
        return True

    deadline = time.time() + timeout
    next_click = time.time() + first_wait
    clicks = 0
    attempts = 0

    while time.time() < deadline:
        if turnstile_token(sb):
            print(f"✅ {tag}已通过(已获取 token)")
            return True

        if time.time() >= next_click:
            clicks += 1
            apply_timezone(sb)
            dismiss_overlays(sb)
            time.sleep(0.8)

            st = js(sb, TURNSTILE_STATE_JS, {}) or {}
            print(f"🔎 第 {clicks} 轮状态: present={st.get('present')} iframe={st.get('iframe')} "
                  f"wrap={st.get('wrapRect')} box={st.get('box')} token={st.get('token')} "
                  f"ts={st.get('ts')} win={st.get('win')} env={st.get('env')}")
            cdp_ifr = _cdp_turnstile_iframes(sb)
            if cdp_ifr is not None:
                print(f"🔎 CDP 穿透 iframe: {cdp_ifr}")

            if st.get("present") or st.get("iframe"):
                tier = attempts % 4
                attempts += 1
                print(f"🖱️ 第 {clicks} 次点击 Turnstile 验证框 (方式 {tier + 1}/4)...")
                click_turnstile(sb, tier=tier, xpad=xpad)
                try:
                    sb.save_screenshot("turnstile_debug.png")
                    time.sleep(1.5)
                    sb.save_screenshot("turnstile_after.png")
                except Exception:
                    pass
            else:
                print(f"⏳ {tag}组件尚未渲染, 不点击, 等待 token...")

            next_click = time.time() + click_retry + random.uniform(0, click_jitter)
        time.sleep(2)

    ok = bool(turnstile_token(sb))
    print(f"{'✅' if ok else '❌'} {tag}{'已通过' if ok else '未通过'}")
    return ok


def handle_turnstile(sb, timeout=150, tag="Turnstile") -> bool:
    print("🛡️ 处理 Turnstile 验证...")
    return solve_turnstile(sb, timeout=timeout, tag=tag, first_wait=FIRST_WAIT)


# 获取当前出口ip
def get_current_ip(proxy_server: str = "") -> str:
    proxies = None
    if proxy_server:
        proxies = {"http": proxy_server, "https": proxy_server}
    response = requests.get("https://api.ip.sb/ip", proxies=proxies, timeout=15)
    response.raise_for_status()
    return response.text.strip()


# 时间格式化
def format_countdown(countdown_str: str) -> str:
    try:
        h, m, _ = countdown_str.split(':')
        h = int(h)
        m = int(m)
        if h > 0:
            return f"{h}h{m}min"
        else:
            return f"{m}min"
    except Exception:
        return countdown_str


# 归一化日期
def normalize_date(date_str: str) -> str:
    date_str = date_str.strip()
    if '/' in date_str:
        parts = date_str.split('/')
        if len(parts) == 3:
            if len(parts[2]) == 4:
                return f"{parts[2]}/{int(parts[0]):02d}/{int(parts[1]):02d}"
            if len(parts[0]) == 4:
                return f"{parts[0]}/{int(parts[1]):02d}/{int(parts[2]):02d}"
    return date_str


DATE_RE = r"(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2}|\d{4}/\d{1,2}/\d{1,2})"


def extract_expiry_date(page_source: str) -> str:
    patterns = [
        r"(?:[Ee]xpires(?:\s+on)?|[Ee]xpiry(?:\s+date)?)\s*[:\-]?\s*" + DATE_RE,
        DATE_RE,
    ]
    for pattern in patterns:
        match = re.search(pattern, page_source)
        if match:
            return normalize_date(match.group(1))
    return None


def get_expiry_from_dom(sb) -> str:
    for selector in ['span.st-meta', '.st-meta', '[class*="st-meta"]']:
        try:
            if sb.is_element_present(selector):
                match = re.search(DATE_RE, sb.get_text(selector))
                if match:
                    return normalize_date(match.group(1))
        except Exception:
            pass
    return None


# ---------- 续期按钮扫描与点击 ----------
def find_renew_button(sb, timeout=20):
    """
    轮询账单页, 扫描所有 button/a/[role=button] 中文本包含 Renew 的元素。
    优先返回可见且可用的按钮; 若始终隐藏但 DOM 中存在未禁用按钮, 作为兜底返回。
    返回 (button_text_or_None, countdown_or_None, diag_text)
    """
    ensure_desktop_viewport(sb)
    deadline = time.time() + timeout
    last_diag = None
    hidden_candidate = None

    while time.time() < deadline:
        dismiss_overlays(sb)
        try:
            data = js(sb, """
                var res = [];
                var els = document.querySelectorAll('button, a, [role="button"], input[type="button"], input[type="submit"]');
                for (var i = 0; i < els.length; i++) {
                    var el = els[i];
                    var txt = (el.innerText || el.value || el.textContent || '').trim().replace(/\\s+/g, ' ');
                    if (/renew/i.test(txt)) {
                        var r = el.getBoundingClientRect();
                        var cs = window.getComputedStyle(el);
                        var visible = r.width > 0 && r.height > 0 &&
                                      cs.display !== 'none' &&
                                      cs.visibility !== 'hidden' &&
                                      cs.opacity !== '0';
                        var hiddenReason = '';
                        if (!visible) {
                            var cur = el;
                            for (var d = 0; d < 8 && cur; d++) {
                                var ccs = window.getComputedStyle(cur);
                                if (ccs.display === 'none') { hiddenReason = 'display:none@' + cur.tagName + '.' + (typeof cur.className === 'string' ? cur.className.slice(0,40) : ''); break; }
                                if (ccs.visibility === 'hidden') { hiddenReason = 'visibility:hidden@' + cur.tagName; break; }
                                cur = cur.parentElement;
                            }
                            if (!hiddenReason) hiddenReason = 'zero-size';
                        }
                        res.push({
                            tag: el.tagName,
                            text: txt.slice(0, 160),
                            cls: (typeof el.className === 'string' ? el.className : ''),
                            id: el.id || '',
                            disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
                            visible: visible,
                            hiddenReason: hiddenReason,
                            rect: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]
                        });
                    }
                }
                return JSON.stringify(res);
            """, "[]")
        except Exception as e:
            print(f"⚠️ 扫描续期按钮异常: {e}")
            time.sleep(1.5)
            continue

        last_diag = data
        try:
            items = json.loads(data) if isinstance(data, str) else (data or [])
        except Exception:
            items = []

        if items:
            print(f"🔎 找到 {len(items)} 个含 Renew 的元素:")
            for it in items:
                print(f"   - {it.get('tag')} visible={it.get('visible')} disabled={it.get('disabled')} "
                      f"rect={it.get('rect')} reason='{it.get('hiddenReason','')}' "
                      f"class='{it.get('cls','')[:60]}' text='{it.get('text','')[:80]}'")

        for it in items:
            text = it.get("text", "")
            m = re.search(r"(?:Renew\s+in|Renewal\s+cooldown)\s*(\d{1,2}:\d{2}:\d{2})", text, re.I)
            if m and it.get("visible"):
                return None, m.group(1), text
            if re.search(r"\bRenew\b", text, re.I) and not it.get("disabled"):
                if it.get("visible"):
                    return text, None, text
                if hidden_candidate is None:
                    hidden_candidate = text

        time.sleep(1.5)

    if hidden_candidate:
        print(f"⚠️ 未找到可见续期按钮, 将使用隐藏候选按钮兜底: '{hidden_candidate}'")
        return hidden_candidate, None, last_diag

    print(f"🔎 续期按钮诊断(未找到可用按钮): {last_diag}")
    return None, None, last_diag


def click_renew_by_text(sb, button_text) -> bool:
    """点击文本匹配的续期按钮。优先可见元素，再回退隐藏元素 JS 点击，最后 XPath。"""
    safe = json.dumps(button_text)
    clicked = js(sb, f"""
        var target = {safe};
        var els = document.querySelectorAll('button, a, [role="button"], input[type="button"], input[type="submit"]');
        for (var i = 0; i < els.length; i++) {{
            var el = els[i];
            var txt = (el.innerText || el.value || el.textContent || '').trim().replace(/\\s+/g, ' ');
            if (txt === target) {{
                var r = el.getBoundingClientRect();
                var cs = window.getComputedStyle(el);
                if (r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden') {{
                    el.scrollIntoView({{block: 'center'}});
                    el.click();
                    return 'js_visible_clicked';
                }}
            }}
        }}
        return '';
    """, "")

    if clicked:
        print(f"🖱️ 已点击可见续期按钮: {button_text} ({clicked})")
        return True

    clicked_hidden = js(sb, f"""
        var target = {safe};
        var els = document.querySelectorAll('button, a, [role="button"], input[type="button"], input[type="submit"]');
        for (var i = 0; i < els.length; i++) {{
            var el = els[i];
            var txt = (el.innerText || el.value || el.textContent || '').trim().replace(/\\s+/g, ' ');
            if (txt === target) {{
                try {{ el.click(); return 'js_hidden_clicked'; }} catch (e) {{}}
            }}
        }}
        return '';
    """, "")

    if clicked_hidden:
        print(f"🖱️ 已通过 JS 点击隐藏续期按钮: {button_text} ({clicked_hidden})")
        return True

    try:
        sb.click(f'xpath://*[normalize-space(.)="{button_text}"]', timeout=5)
        print(f"🖱️ 已通过 XPath 点击续期按钮: {button_text}")
        return True
    except Exception as e:
        print(f"⚠️ 点击续期按钮失败: {e}")
        return False


SCRIPT_VERSION = "2026-12-24-swiftshader-tz-v5-desktop-viewport"


# 主流程
def main():
    print("#" * 25)
    print("   Bot-hosting 自动续期")
    print(f"   version: {SCRIPT_VERSION}")
    print("#" * 25)

    IS_PROXY = os.environ.get("IS_PROXY", "false").lower() == "true"
    PROXY_SERVER = os.environ.get("PROXY_SERVER", "").strip() or "http://127.0.0.1:1080"
    HEADLESS = os.environ.get("HEADLESS", "false").lower() == "true"

    sb_kwargs = {"uc": True, "headless": HEADLESS, "locale_code": "en-US"}
    chrome_args = ["--window-size=1280,900"]

    if IS_PROXY:
        print(f"🔗 挂载代理: {PROXY_SERVER}")
        sb_kwargs["proxy"] = PROXY_SERVER
        chrome_args.append("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")
    else:
        print("🍭 未使用代理，直连访问")

    if os.name != "nt":
        sb_kwargs["swiftshader"] = True
        chrome_args.append("--enable-unsafe-swiftshader")

    if chrome_args:
        sb_kwargs["chromium_arg"] = chrome_args

    with SB(**sb_kwargs) as sb:
        ensure_desktop_viewport(sb)
        try:
            ip = get_current_ip(PROXY_SERVER if IS_PROXY else "")
            print(f"📍 当前出口IP: {ip}")
        except Exception as e:
            print(f"⚠️ 获取出口 IP 失败: {e}")

        login_ok = False

        if EMAIL and PASSWORD:
            print("🚀 启动浏览器...")
            try:
                print(f"🌐 访问 {BASE_URL}/login")
                sb.open(f"{BASE_URL}/login")
                sb.wait_for_ready_state_complete()
                ensure_desktop_viewport(sb)
                apply_timezone(sb)
                sb.sleep(5)
                dismiss_overlays(sb)

                sb.click('button[type="submit"]')
                sb.sleep(12)
                dismiss_overlays(sb)

                print("📧 填写邮箱...")
                sb.input('input[type="email"]', EMAIL)
                sb.sleep(3)
                print("🔑 填写密码...")
                sb.input('input[type="password"]', PASSWORD)
                sb.sleep(5)

                if wait_turnstile_present(sb):
                    if not handle_turnstile(sb, timeout=150):
                        print("❌ 登录界面的 Turnstile 验证失败, 打印现场诊断:")
                        try:
                            diag_turnstile_dom(sb)
                        except Exception:
                            pass
                        try:
                            sb.save_screenshot("turnstile_failed.png")
                            print("📸 已保存失败截图: turnstile_failed.png")
                        except Exception:
                            pass
                else:
                    print("ℹ️ 未检测到 Turnstile")

                sb.sleep(1)
                dismiss_overlays(sb)
                sb.click('button[type="submit"]')
                print("🖱️ 提交登录按钮")
                sb.sleep(6)
                sb.wait_for_ready_state_complete()

                sb.open(f"{BASE_URL}/dash/billings")
                sb.wait_for_ready_state_complete()
                ensure_desktop_viewport(sb)
                apply_timezone(sb)
                sb.sleep(3)
                dismiss_overlays(sb)

                current_url = sb.get_current_url()
                current_title = sb.get_title()
                print(f"📝 当前URL: {current_url}, Title: {current_title}")

                if "/dash/billings" in current_url and "/login" not in current_url and "error=" not in current_url:
                    login_ok = True
                    print("✅ Password 登录成功,当前已到达账单页")
                else:
                    print(f"❌ Password 登录后仍未到达账单页，当前URL: {current_url}")
            except Exception as e:
                print(f"❌ Password 登录过程异常: {type(e).__name__}: {str(e)[:150]}")

        if not login_ok:
            send_telegram_message(format_notification("❌ 登录失败", error="Password 登录失败"))
            return

        # 提取当前到期日期
        sb.sleep(3)
        ensure_desktop_viewport(sb)
        dismiss_overlays(sb)
        try:
            page_source = sb.get_page_text() + "\n" + sb.get_page_source()
        except Exception:
            page_source = sb.get_page_source()
        current_expiry = get_expiry_from_dom(sb) or extract_expiry_date(page_source)
        if current_expiry:
            print(f"📅 当前到期日期: {current_expiry}")
        else:
            print("⚠️ 未能提取当前到期日期")

        # 扫描续期按钮 / 冷却倒计时
        print("🔎 正在扫描续期按钮...")
        outer_renew_text, countdown_text, button_diag_text = find_renew_button(sb, timeout=20)

        if outer_renew_text:
            print(f"✅ 续期按钮可用: '{outer_renew_text}'")
        elif countdown_text:
            print(f"⏳ 续期冷却中, 未到续期时间: '{button_diag_text}'")
        else:
            print(f"⚠️ 未找到续期按钮或倒计时, 最后诊断: {button_diag_text}")

        if outer_renew_text:
            print("🔄 点击外部续期按钮，等待验证窗口...")
            try:
                sb.sleep(2)
                ensure_desktop_viewport(sb)
                dismiss_overlays(sb)
                click_renew_by_text(sb, outer_renew_text)
                sb.sleep(10)
            except Exception as e:
                print(f"❌ 点击外部按钮失败: {e}")
                send_telegram_message(format_notification("❌ 续期失败", error="点击外部续期按钮出错"))
                return

            # 若弹出整页广告插页 (google_vignette), 先关闭; 关不掉才刷新重试一次
            for _ in range(3):
                if not is_ad_vignette(sb):
                    break
                print("🖼️ 检测到广告插页 (google_vignette), 尝试点击 Close 关闭...")
                clicked_close = close_ad_vignette(sb)
                sb.sleep(2)
                if clicked_close and not is_ad_vignette(sb):
                    print("✅ 广告插页已关闭")
                    break
                print("🔄 关闭失败, 刷新页面并重新点击续期按钮...")
                try:
                    sb.refresh()
                    sb.wait_for_ready_state_complete()
                except Exception:
                    pass
                sb.sleep(4)
                ensure_desktop_viewport(sb)
                dismiss_overlays(sb)
                try:
                    click_renew_by_text(sb, outer_renew_text)
                    sb.sleep(12)
                except Exception as e:
                    print(f"⚠️ 重新点击续期按钮失败: {e}")

            # 等待续期弹窗 / Turnstile, 同时处理 "Continue with the free plan" 提示框
            continue_selectors = [
                'button:contains("Continue with the free plan")',
                'div[role="dialog"] button.btn-ghost:contains("Continue with the free plan")',
                'xpath://button[contains(normalize-space(.), "Continue with the free plan")]',
            ]

            deadline = time.time() + 25
            while time.time() < deadline:
                dismiss_overlays(sb)

                clicked_continue = False
                for sel in continue_selectors:
                    try:
                        if sb.is_element_visible(sel):
                            sb.click(sel)
                            clicked_continue = True
                            print("🖱️ 已点击 'Continue with the free plan' 按钮, 等待续期弹窗...")
                            sb.sleep(5)
                            break
                    except Exception:
                        pass
                if clicked_continue:
                    continue

                if wait_turnstile_present(sb, timeout=1):
                    break
                try:
                    if sb.is_element_present('div[role="dialog"]'):
                        break
                except Exception:
                    pass
                sb.sleep(1)

            print("🧹 清理续期弹窗上的隐私弹窗和底部广告...")
            dismiss_overlays(sb)
            sb.sleep(2)

            # 处理弹窗中的 Turnstile
            turnstile_passed = True
            if wait_turnstile_present(sb, timeout=20):
                turnstile_passed = handle_turnstile(sb, timeout=150)
            else:
                print("ℹ️ 弹窗内未检测到 Turnstile (20s), 可能无需验证或加载异常")

            if not turnstile_passed:
                print("❌ Turnstile 验证最终未通过, 打印现场诊断:")
                try:
                    diag_turnstile_dom(sb)
                except Exception:
                    pass
                try:
                    sb.save_screenshot("turnstile_failed.png")
                    print("📸 已保存失败截图: turnstile_failed.png")
                except Exception:
                    pass
                print("❌ Turnstile 验证最终未通过，脚本退出")
                send_telegram_message(format_notification("❌ 续期失败", error="Turnstile 验证未通过"))
                return

            # 点击续期按钮前再清理一次底部广告和隐私弹窗
            print("⏳ 等待续期按钮可用并点击...")
            time.sleep(4)
            dismiss_overlays(sb)
            sb.sleep(1)

            modal_button_clicked = False
            try:
                selector = 'div[role="dialog"] button.btn-primary'
                sb.click(selector, timeout=8)
                modal_button_clicked = True
                print("✅ 已点击续期按钮 (btn-primary)")
            except Exception as e:
                print(f"主选择器点击失败: {e}")

            if not modal_button_clicked:
                for fb_sel in [
                    'button:contains("Renew for")',
                    'div[role="dialog"] button:contains("Renew")',
                ]:
                    try:
                        sb.click(fb_sel, timeout=5)
                        modal_button_clicked = True
                        print(f"✅ 已点击续期按钮 ({fb_sel})")
                        break
                    except Exception:
                        pass

            if not modal_button_clicked:
                clicked_js = js(sb, """
                    var btns = document.querySelectorAll('div[role="dialog"] button, button');
                    for (var i = 0; i < btns.length; i++) {
                        var t = (btns[i].innerText || '').trim();
                        if (/Renew\\s+for\\s+\\d+/i.test(t) || t === 'Renew for 4 days') {
                            btns[i].click();
                            return t;
                        }
                    }
                    return '';
                """, "")
                if clicked_js:
                    modal_button_clicked = True
                    print(f"✅ 已通过 JS 点击续期按钮: {clicked_js}")

            if not modal_button_clicked:
                print("❌ 未能点击弹窗内的续期确认按钮")
                send_telegram_message(format_notification("❌ 续期失败", error="续期确认按钮不可点击"))
                return

            sb.sleep(5)
            sb.refresh()
            print("⏳ 等待新的过期时间...")
            sb.wait_for_ready_state_complete()
            sb.sleep(3)
            ensure_desktop_viewport(sb)
            dismiss_overlays(sb)

            # 提取新的到期日期和倒计时
            try:
                new_page_text = sb.get_page_text() + "\n" + sb.get_page_source()
            except Exception:
                new_page_text = sb.get_page_source()
            new_expiry = get_expiry_from_dom(sb) or extract_expiry_date(new_page_text)
            new_match = re.search(r"(?:Renewal cooldown|Renew in)\s+(\d{1,2}:\d{2}:\d{2})", new_page_text, re.I)

            if new_match:
                new_countdown = new_match.group(1)
                print(f"✅ 续期成功！新的倒计时: {new_countdown}")
                if new_expiry:
                    print(f"📅 新的到期日期: {new_expiry}")
                send_telegram_message(
                    format_notification(
                        "✅ 续期成功",
                        extra=f"⏱️ 可续期时间: {format_countdown(new_countdown)}后",
                        expiry_date=new_expiry or "（未获取到）"
                    )
                )
            else:
                if new_expiry and new_expiry != current_expiry:
                    print(f"✅ 续期成功，到期日期已更新为: {new_expiry}")
                    send_telegram_message(
                        format_notification(
                            "✅ 续期成功",
                            extra="到期日期已更新",
                            expiry_date=new_expiry
                        )
                    )
                else:
                    print("⚠️ 续期结果未知，到期日期未变化，请手动检查")
                    send_telegram_message(
                        format_notification(
                            "⚠️ 续期可能未成功",
                            extra="请登录后台检查",
                            expiry_date=current_expiry or "（未获取到）"
                        )
                    )
        else:
            if countdown_text:
                friendly = format_countdown(countdown_text)
                print(f"⏳ 未到续期时间，倒计时: {countdown_text} ({friendly})")
                send_telegram_message(
                    format_notification(
                        "⏳ 未到续期时间",
                        extra=f"⏱️ 可续期时间: {friendly}后",
                        expiry_date=current_expiry or "（未获取到）"
                    )
                )
            else:
                print("ℹ️ 未找到续期按钮或倒计时，状态未知")
                send_telegram_message(
                    format_notification(
                        "ℹ️ 无需续期",
                        extra="当前状态未知，请手动检查",
                        expiry_date=current_expiry or "（未获取到）"
                    )
                )

        print("🏁 脚本执行完毕")


if __name__ == "__main__":
    main()

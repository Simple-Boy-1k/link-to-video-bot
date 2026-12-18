import os
import re
import json
import base64

def _json_to_netscape(data):
    if not isinstance(data, list):
        return []
    lines = []
    for c in data:
        if not isinstance(c, dict):
            continue
        domain = str(c.get("domain", "")).strip()
        name = str(c.get("name", "")).strip()
        val = str(c.get("value", ""))
        if not domain or not name:
            continue
        flag = "TRUE" if domain.startswith(".") else "FALSE"
        path = str(c.get("path", "/") or "/")
        secure = "TRUE" if c.get("secure") else "FALSE"
        exp_raw = c.get("expirationDate", c.get("expiry", 0))
        try:
            exp = str(int(float(exp_raw))) if exp_raw else "0"
        except Exception:
            exp = "0"
        lines.append("\t".join([domain, flag, path, secure, exp, name, val]))
    return lines

def _normalize_cookies(raw):
    raw = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return ""
    if "\\n" in raw and "\n" not in raw:
        raw = raw.replace("\\n", "\n").replace("\\t", "\t")
    if raw.startswith("[") or raw.startswith("{"):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and isinstance(parsed.get("cookies"), list):
                parsed = parsed["cookies"]
            lines = _json_to_netscape(parsed)
            if lines:
                return "# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n"
        except Exception:
            return ""
    valid_rows = []
    for line in raw.split("\n"):
        s = line.rstrip("\r\n")
        if not s.strip():
            continue
        if s.lstrip().startswith("#") and not s.lstrip().startswith("#HttpOnly_"):
            continue
        parts = s.split("\t")
        if len(parts) == 7 and parts[1].upper() in ("TRUE", "FALSE") and parts[3].upper() in ("TRUE", "FALSE"):
            parts[1] = parts[1].upper()
            parts[3] = parts[3].upper()
            valid_rows.append("\t".join(parts))
            continue
        sp = re.split(r"\s+", s.strip(), maxsplit=6)
        if len(sp) == 7 and sp[1].upper() in ("TRUE", "FALSE") and sp[3].upper() in ("TRUE", "FALSE"):
            sp[1] = sp[1].upper()
            sp[3] = sp[3].upper()
            valid_rows.append("\t".join(sp))
    if valid_rows:
        return "# Netscape HTTP Cookie File\n" + "\n".join(valid_rows) + "\n"
    return ""

def get_cookie_file():
    candidates = []
    b64 = re.sub(r"\s+", "", os.environ.get("COOKIES_B64", ""))
    if b64:
        try:
            candidates.append(base64.b64decode(b64).decode("utf-8", errors="ignore"))
        except Exception:
            pass
    raw = os.environ.get("COOKIES_TXT", "").strip()
    if raw:
        candidates.append(raw)
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cookies.txt")
    if os.path.exists(local) and os.path.getsize(local) > 20:
        try:
            with open(local, "r", encoding="utf-8", errors="ignore") as f:
                candidates.append(f.read())
        except Exception:
            pass
    for c in candidates:
        fixed = _normalize_cookies(c)
        if fixed:
            out = "/tmp/cookies.txt"
            with open(out, "w", encoding="utf-8") as f:
                f.write(fixed)
            return out
    return None

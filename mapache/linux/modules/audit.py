"""Security audit: reads the configuration and explains it. It never changes anything nor uses the network."""
import base64
import binascii
import os
import re
import subprocess
import time
from dataclasses import dataclass
from itertools import count
from pathlib import Path

from ..core import privs
from ..core.paths import HOME
from ..i18n import t
from ..ui import screen
from ..ui.console import CYN, GRN, GRY, RED, YEL, B, R, safe, term_width, width

# Worst first: this is also the order on screen.
LEVELS = {"bad": ("✗", RED), "warn": ("!", YEL), "unknown": ("?", CYN), "info": ("·", CYN), "ok": ("✓", GRN)}


@dataclass
class Finding:
    level: str
    key: str  # audit.<key> is the title; .why and .fix are optional
    args: dict


def F(level: str, key: str, **args) -> Finding:
    return Finding(level, key, args)


# --- Reading the system ---

def _run(*cmd) -> tuple:
    """(exit code, stdout, stderr). Code -1 when the command could not run."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=30, **privs.child_c())
    except (OSError, subprocess.SubprocessError):
        return -1, "", ""
    return r.returncode, r.stdout, r.stderr


def _read(path) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _active(unit: str) -> bool:
    return _run("systemctl", "is-active", unit)[1].strip() == "active"


def _names(items, limit: int = 8) -> str:
    items = list(items)
    more = f" (+{len(items) - limit})" if len(items) > limit else ""
    return ", ".join(items[:limit]) + more


# --- Network ---

def firewall(admin: bool) -> list:
    if _active("ufw"):
        conf = _read("/etc/ufw/ufw.conf") or ""
        on = re.search(r"^\s*ENABLED\s*=\s*[\"']?yes", conf, re.M | re.I) is not None
        if admin:
            with privs.root():
                on = "Status: active" in _run("ufw", "status")[1]
        if on:
            policy = re.search(r'^\s*DEFAULT_INPUT_POLICY="?(\w+)', _read("/etc/default/ufw") or "", re.M)
            if policy and policy[1].upper() == "ACCEPT":
                return [F("warn", "fw_open")]
            return [F("ok", "fw_on", name="ufw")]
    if _active("firewalld"):
        return [F("ok", "fw_on", name="firewalld")]
    if admin:
        with privs.root():
            code, rules, _ = _run("nft", "list", "ruleset")
        if code == 0:
            return [F("ok", "fw_on", name="nftables") if filters_input(rules) else F("bad", "fw_off")]
    if _active("nftables") or _active("iptables"):
        return [F("unknown", "fw_unknown")]
    return [F("bad", "fw_off")]


def filters_input(rules: str) -> bool:
    """Whether an nftables ruleset drops or rejects something that comes in."""
    for table in re.split(r"^table ", rules, flags=re.M):
        chains = dict(re.findall(r"chain (\S+) \{(.*?)\}[ \t]*$", table, re.M | re.S))
        todo, seen = [n for n, body in chains.items() if "hook input" in body], set()
        while todo:  # only what incoming traffic goes through: other chains do not protect it
            name = todo.pop()
            if name in seen or name not in chains:
                continue
            seen.add(name)
            if re.search(r"\bdrop\b|\breject\b", chains[name]):
                return True
            todo += re.findall(r"\b(?:jump|goto) ([^\s;,}]+)", chains[name])
    return False


def parse_ss(text: str) -> list:
    """[(proto, port, program)] reachable from other machines, from `ss -Htulnp`."""
    found = {}
    for line in text.splitlines():
        f = line.split()
        if len(f) < 5:
            continue
        addr, _, port = f[4].rpartition(":")
        addr = addr.strip("[]").split("%")[0]
        if addr.startswith(("127.", "224.", "239.", "ff")) or addr in ("::1", "::ffff:127.0.0.1") or not port.isdigit():
            continue
        prog = re.search(r'\(\("([^"]+)"', line)
        key = (f[0], int(port))
        found[key] = found.get(key) or (prog[1] if prog else "")
    return [(proto, port, prog) for (proto, port), prog in sorted(found.items())]


def ports(admin: bool, filtered: bool) -> list:
    with privs.root():
        code, out, _ = _run("ss", "-Htulnp")
    if code != 0:
        return [F("unknown", "ports_unknown")]
    tcp = [(port, prog) for proto, port, prog in parse_ss(out) if proto == "tcp"]
    if not tcp:
        return [F("ok", "ports_none")]
    names = _names(f"{port} ({prog or t('audit.no_name')})" for port, prog in tcp)
    out = [F("info" if filtered else "warn", "ports_filtered" if filtered else "ports_open", n=len(tcp), list=names)]
    docker = [str(port) for port, prog in tcp if prog == "docker-proxy"]
    if docker and filtered:  # Docker writes its own rules, ahead of ufw's
        out.append(F("warn", "ports_docker", list=_names(docker)))
    return out


def ssh_server(admin: bool) -> list:
    if not any(map(_active, ("sshd", "sshd.socket", "ssh", "ssh.socket"))):  # Debian calls it ssh
        return [F("ok", "ssh_off")]
    if not admin:
        return [F("unknown", "ssh_root")]
    with privs.root():
        code, out, _ = _run("sshd", "-T")
    if code != 0:
        return [F("unknown", "ssh_unreadable")]
    return ssh_findings(out)


def ssh_findings(config: str) -> list:
    """From the effective configuration printed by `sshd -T`."""
    conf = dict(line.lower().partition(" ")[::2] for line in config.splitlines())
    out = []
    if conf.get("permitemptypasswords") == "yes":
        out.append(F("bad", "ssh_empty"))
    passwords = conf.get("passwordauthentication") == "yes" or conf.get("kbdinteractiveauthentication") == "yes"
    if conf.get("permitrootlogin") == "yes":
        out.append(F("bad" if passwords else "warn", "ssh_rootlogin"))
    if passwords:
        out.append(F("warn", "ssh_password"))
    return out or [F("ok", "ssh_good")]


# --- Disk and boot ---

def encryption(admin: bool) -> list:
    out = []
    plain, unknown = [], False
    for mount in ("/", "/home"):
        code, src, _ = _run("findmnt", "-no", "SOURCE", "--target", mount)
        types = _run("lsblk", "-nrso", "TYPE", src.split("[")[0].strip())[1].split() if code == 0 else []
        if not types:
            unknown = True
        elif "crypt" not in types:
            plain.append(mount)
    if plain:
        out.append(F("warn", "luks_off", list=" ".join(plain)))
    elif unknown:
        out.append(F("unknown", "luks_unknown"))
    else:
        out.append(F("ok", "luks_on"))
        swaps = [x.split()[0] for x in (_read("/proc/swaps") or "").splitlines()[1:] if x.split()]
        # A swap file lives in a file system: only partitions can fall outside the encryption.
        clear = [s for s in swaps if s.startswith("/dev/") and "zram" not in s
                 and "crypt" not in _run("lsblk", "-nrso", "TYPE", s)[1].split()]
        if clear:
            out.append(F("warn", "swap_clear", list=_names(clear)))
    return out


def secure_boot(admin: bool) -> list:
    if not os.path.isdir("/sys/firmware/efi"):
        return [F("info", "sb_bios")]
    try:
        var = next(Path("/sys/firmware/efi/efivars").glob("SecureBoot-*"))
        on = var.read_bytes()[4:5] == b"\x01"
    except (OSError, StopIteration):
        return [F("unknown", "sb_unknown")]
    return [F("ok", "sb_on") if on else F("info", "sb_off")]


# --- System ---

def updates(admin: bool) -> list:
    out = []
    if os.path.isdir("/usr/lib/modules") and not os.path.isdir(f"/usr/lib/modules/{os.uname().release}"):
        out.append(F("warn", "reboot"))
    stamps = re.findall(r"^\[(\d{4}-\d\d-\d\d)[^\]]*\] \[PACMAN\] starting full system upgrade",
                        _read("/var/log/pacman.log") or "", re.M)
    if not stamps:
        return [*out, F("unknown", "upd_unknown")]
    days = max(0, int((time.time() - time.mktime(time.strptime(stamps[-1], "%Y-%m-%d"))) // 86400))
    return [*out, F("warn", "upd_old", days=days) if days > 30 else F("ok", "upd_ok", days=days)]


def cpu(admin: bool) -> list:
    weak = []
    try:
        for p in sorted(Path("/sys/devices/system/cpu/vulnerabilities").iterdir()):
            if (_read(p) or "").startswith("Vulnerable"):
                weak.append(p.name)
    except OSError:
        return [F("unknown", "cpu_unknown")]
    return [F("warn", "cpu_weak", list=_names(weak)) if weak else F("ok", "cpu_ok")]


# name: values that leave a protection off
SYSCTL = {"kernel.randomize_va_space": "01", "fs.protected_symlinks": "0", "fs.protected_hardlinks": "0",
          "kernel.yama.ptrace_scope": "0", "kernel.kptr_restrict": "0", "kernel.dmesg_restrict": "0",
          "kernel.unprivileged_bpf_disabled": "0", "net.ipv4.tcp_syncookies": "0"}


def kernel(admin: bool) -> list:
    # Some kernels lack a setting: that is not a problem, but reading none of them is.
    now = {k: v.strip() for k in SYSCTL if (v := _read("/proc/sys/" + k.replace(".", "/")))}
    weak = [k for k, v in now.items() if v in SYSCTL[k]]
    out = [F("warn", "sysctl_weak", list=_names(weak)) if weak else
           F("ok", "sysctl_ok") if now else F("unknown", "sysctl_unknown")]
    lsm = (_read("/sys/kernel/security/lsm") or "").split(",")
    if lsm != [""] and not {"apparmor", "selinux"} & {x.strip() for x in lsm}:
        out.append(F("info", "mac_off"))
    return out


def special_files(admin: bool) -> list:
    """Programs that run as root for anyone, and system files that anyone can change."""
    # Exit code 1 only means that some folder was unreadable.
    code, text, _ = _run("find", "/usr", "/opt", "/etc", "-type", "f", "(", "(", "-perm", "/6000", "-perm", "/111",
                         "-printf", "s%p\\0", ")", ",", "(", "-perm", "-0002", "-printf", "w%p\\0", ")", ")")
    if code == -1:
        return [F("unknown", "files_unknown")]
    rows = text.split("\0")
    suid, open_ = ([x[1:] for x in rows if x[:1] == kind] for kind in "sw")
    out = []
    if open_:
        out.append(F("bad", "files_open", list=_names(open_, 5)))
    if suid:
        code, _, err = _run("pacman", "-Qqo", "--", *suid)
        orphans = re.findall(r"No package owns (.+)", err)
        if code == -1:
            out.append(F("unknown", "suid_unknown"))
        elif orphans:
            out.append(F("warn", "suid_orphan", list=_names(orphans, 5)))
    return out or [F("ok", "files_ok")]


# --- Accounts ---

def accounts(admin: bool) -> list:
    out = []
    rows = [x.split(":") for x in (_read("/etc/passwd") or "").splitlines()]
    twins = [r[0] for r in rows if len(r) > 2 and r[2] == "0" and r[0] != "root"]
    if twins:
        out.append(F("bad", "uid0", list=_names(twins)))
    user = next((r[0] for r in rows if len(r) > 5 and r[5] == str(HOME)), "")
    strong = [x.split(":")[0] for x in (_read("/etc/group") or "").splitlines()
              if x.split(":")[0] in ("docker", "lxd", "incus-admin", "disk") and user in x.split(":")[-1].split(",")]
    if user and strong:
        out.append(F("warn", "groups", list=_names(strong)))
    if not admin:
        return [*out, F("unknown", "accounts_root")]
    with privs.root():
        shadow = _read("/etc/shadow")
        rules = sudo_rules()
    if shadow is None or rules is None:
        out.append(F("unknown", "accounts_unreadable"))
    empty = [x.split(":")[0] for x in (shadow or "").splitlines() if x.count(":") > 1 and x.split(":")[1] == ""]
    if empty:
        out.append(F("bad", "no_password", list=_names(empty)))
    if rules:
        out.append(F("warn", "nopasswd", list=" · ".join(rules[:4])))
    return out or [F("ok", "accounts_ok")]


def sudo_rules() -> list | None:
    """sudo rules that do not ask for a password. None if they cannot be read."""
    try:
        extra = sorted(p for p in Path("/etc/sudoers.d").iterdir() if "." not in p.name and not p.name.endswith("~"))
    except FileNotFoundError:
        extra = []
    except OSError:
        return None
    texts = [_read(p) for p in (Path("/etc/sudoers"), *extra)]
    if None in texts:
        return None
    lines = [x.strip() for text in texts for x in (text or "").replace("\\\n", " ").splitlines()]
    return [x for x in lines if not x.startswith("#") and re.search(r"\bNOPASSWD\b|!\s*authenticate\b", x)]


def autologin(admin: bool) -> list:
    files = [Path("/etc/sddm.conf"), Path("/etc/gdm/custom.conf"), Path("/etc/lightdm/lightdm.conf")]
    try:
        files += sorted(Path("/etc/sddm.conf.d").glob("*.conf"))
    except OSError:
        pass
    text = "\n".join(_read(f) or "" for f in files)
    gdm = re.search(r"^\s*AutomaticLoginEnable\s*=\s*true", text, re.M | re.I)
    if gdm or autologin_user(text):
        return [F("info", "autologin")]
    return []


def autologin_user(text: str) -> bool:
    section = ""
    for line in map(str.strip, text.splitlines()):
        if line.startswith("["):
            section = line.lower()
        elif re.match(r"autologin-user\s*=\s*\S", line) or (section == "[autologin]" and re.match(r"User\s*=\s*\S", line)):
            return True
    return False


# --- Home ---

def key_is_open(data: bytes) -> bool | None:
    """True if a private key has no passphrase, None if this is not a private key."""
    head = data[:4096]
    if b"PRIVATE KEY-----" not in head:
        return None
    if b"BEGIN OPENSSH PRIVATE KEY" in head:
        body = b"".join(head.split(b"-----")[2].split())
        try:
            raw = base64.b64decode(body[:64])
        except (binascii.Error, ValueError):
            return None
        magic = b"openssh-key-v1\0"
        if not raw.startswith(magic):
            return None
        n = int.from_bytes(raw[len(magic):len(magic) + 4], "big")
        return raw[len(magic) + 4:len(magic) + 4 + n] == b"none"  # name of the cipher
    return b"ENCRYPTED" not in head


def home_files(admin: bool) -> list:
    out, loose, naked = [], [], []

    def mode(p) -> int:
        try:
            return p.stat().st_mode
        except OSError:
            return 0
    if mode(HOME) & 0o007:
        out.append(F("warn", "home_open"))
    secret = [HOME / x for x in (".gnupg", ".netrc", ".git-credentials", ".aws/credentials", ".config/gh/hosts.yml")]
    try:
        keys = sorted(p for p in (HOME / ".ssh").iterdir() if p.is_file() and p.suffix != ".pub")
    except OSError:
        keys = []
    for p in keys:
        try:
            with p.open("rb") as f:
                no_pass = key_is_open(f.read(4096))
        except OSError:
            continue
        if no_pass is None:
            continue
        secret.append(p)
        if no_pass:
            naked.append(p.name)
    loose = [str(p).replace(str(HOME), "~", 1) for p in secret if mode(p) & 0o077]
    if loose:
        out.append(F("bad", "secrets_open", list=_names(loose)))
    if naked:
        out.append(F("warn", "keys_naked", n=len(naked), list=_names(naked)))
    if (HOME / ".git-credentials").exists():
        out.append(F("warn", "git_plain"))
    return out or [F("ok", "home_ok")]


# --- Report ---

CHECKS = [("net", firewall), ("net", ssh_server), ("disk", encryption), ("disk", secure_boot), ("system", updates),
          ("system", cpu), ("system", kernel), ("accounts", accounts), ("accounts", autologin), ("home", home_files),
          ("files", special_files)]


def collect(admin: bool, step=lambda area: None) -> list:
    out = []
    for area, check in CHECKS:
        step(area)
        got = check(admin)
        out += got
        if check is firewall:
            out += ports(admin, filtered=got[0].key == "fw_on")
    return sorted(out, key=lambda f: list(LEVELS).index(f.level))


def _text(key: str, args: dict) -> str:
    text = t(key, **args)
    return "" if text == key else text


def _totals(totals: dict, W: int) -> list:
    lines = [""]
    for lv, (icon, col) in LEVELS.items():
        if totals[lv]:
            part = f"   {col}{B}{icon} {totals[lv]}{R} {t('audit.n_' + lv)}"
            if lines[-1] and width(lines[-1] + part) > W - 2:
                lines.append("")
            lines[-1] += part
    return [x[1:] for x in lines]


def render(found: list, W: int, admin: bool, keys: bool = True) -> list:
    totals = {lv: sum(1 for f in found if f.level == lv) for lv in LEVELS}
    out = ["", *_totals(totals, W), ""]
    todo = totals["bad"] + totals["warn"]
    out += [f"  {x}" for x in screen.wrap(t("audit.todo" if todo else "audit.clean"), W - 5)]
    if totals["unknown"] and not admin:
        out += [f"  {CYN}{x}{R}" for x in screen.wrap(t("audit.as_root" if keys else "audit.with_sudo"), W - 5)]
    for lv, (icon, col) in LEVELS.items():
        if not totals[lv]:
            continue
        out += ["", f"{col}▌{R} {B}{col}{t('audit.s_' + lv)}{R}", ""]
        for f in (x for x in found if x.level == lv):
            args = {k: safe(str(v)) for k, v in f.args.items()}
            title, *rest = screen.wrap(_text(f"audit.{f.key}", args), W - 8)
            out += [f"  {col}{icon}{R} {B}{title}{R}", *(f"    {B}{x}{R}" for x in rest)]
            if lv == "ok":
                continue
            out += [f"    {GRY}{x}{R}" for x in screen.wrap(_text(f"audit.{f.key}.why", args), W - 8) if x]
            fix = _text(f"audit.{f.key}.fix", args)
            for i, x in enumerate(screen.wrap(fix, W - 10) if fix else []):
                out.append(f"    {GRN}{'→' if i == 0 else ' '}{R} {x}")
            out.append("")
        if out[-1] == "":
            out.pop()
    return [*out, ""]


def run(ctx):
    title = t("menu.audit").upper()
    ticks = count()

    def step(area):
        screen.progress(title, [t(f"audit.step_{area}"), f"{GRY}{t('audit.readonly')}{R}"], next(ticks))

    while True:
        if not screen.tui_supported():
            print("\n".join(render(collect(ctx.admin), term_width(), ctx.admin, keys=False)))
            return
        with screen.AltScreen():
            found = collect(ctx.admin, step)
            root = not ctx.admin and ctx.reopen_as_root
            keys = t("keys.audit") + (f"|a={t('home.admin')}" if root else "")
            key = screen.view(title, render(found, screen.size()[0], ctx.admin), keys=keys, topic="audit",
                              info=f"{GRY}{t('audit.readonly')}{R}", extra=("r", "a") if root else ("r",))
        if key == "quit":
            return
        if key == "a":
            ctx.reopen_as_root("audit")

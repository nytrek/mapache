"""The audit must not raise false alarms, nor say that something is fine when it could not look."""
import base64
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mapache.linux import i18n
from mapache.linux.modules import audit


def keys(found):
    return {f.key: f.level for f in found}


class Parsers(unittest.TestCase):
    def test_ports(self):
        text = '''tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=1,fd=3))
tcp LISTEN 0 128 [::]:22 [::]:*
tcp LISTEN 0 128 127.0.0.1:631 0.0.0.0:*
tcp LISTEN 0 128 [::1]:631 [::]:*
tcp LISTEN 0 128 127.0.0.53%lo:53 0.0.0.0:*
tcp LISTEN 0 128 [::ffff:127.0.0.1]:6942 *:*
tcp LISTEN 0 128 *:8080 *:*
udp UNCONN 0 0 224.0.0.251:5353 0.0.0.0:* users:(("brave",pid=1,fd=3))
'''
        self.assertEqual(audit.parse_ss(text), [("tcp", 22, "sshd"), ("tcp", 8080, "")])

    def test_ssh(self):
        good = "permitrootlogin no\npasswordauthentication no\nkbdinteractiveauthentication no\npermitemptypasswords no"
        self.assertEqual(keys(audit.ssh_findings(good)), {"ssh_good": "ok"})
        bad = "permitrootlogin yes\npasswordauthentication yes\npermitemptypasswords yes"
        self.assertEqual(keys(audit.ssh_findings(bad)),
                         {"ssh_empty": "bad", "ssh_rootlogin": "bad", "ssh_password": "warn"})

    def test_private_keys(self):
        def key(cipher):
            raw = b"openssh-key-v1\0" + len(cipher).to_bytes(4, "big") + cipher + b"\0" * 80
            return b"-----BEGIN OPENSSH PRIVATE KEY-----\n" + base64.encodebytes(raw) + b"-----END OPENSSH PRIVATE KEY-----"
        self.assertIs(audit.key_is_open(key(b"none")), True)
        self.assertIs(audit.key_is_open(key(b"aes256-ctr")), False)
        self.assertIs(audit.key_is_open(b"-----BEGIN RSA PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\n"), False)
        self.assertIs(audit.key_is_open(b"-----BEGIN RSA PRIVATE KEY-----\nMIIE\n"), True)
        self.assertIsNone(audit.key_is_open(b"Host *\n"))

    def test_autologin(self):
        self.assertTrue(audit.autologin_user("[Autologin]\nUser=ana\n"))
        self.assertFalse(audit.autologin_user("[Autologin]\nUser=\n[Users]\nUser=x\n"))
        self.assertFalse(audit.autologin_user("#autologin-user=ana"))

    def test_nftables(self):
        self.assertFalse(audit.filters_input(""))
        self.assertFalse(audit.filters_input("chain input { type filter hook input priority 0; policy accept; }"))
        self.assertTrue(audit.filters_input("chain input { type filter hook input priority 0; policy drop; }"))

    def test_only_rules_for_incoming_traffic_count(self):
        base = "table ip filter {\n\tchain INPUT {\n\t\ttype filter hook input priority 0; policy accept;\n\t\tjump MINE\n\t}\n"
        forward = "\tchain FORWARD {\n\t\ttype filter hook forward priority 0; policy drop;\n\t}\n"
        self.assertFalse(audit.filters_input(base + "\tchain MINE {\n\t\tudp dport 53 accept\n\t}\n" + forward + "}\n"))
        self.assertTrue(audit.filters_input(base + "\tchain MINE {\n\t\tcounter drop\n\t}\n" + forward + "}\n"))
        sets = "\tchain MINE {\n\t\ttcp dport { 22, 80 } accept\n\t\treject\n\t}\n"
        self.assertTrue(audit.filters_input(base + sets + "}\n"))


class Honesty(unittest.TestCase):
    def test_nothing_readable_is_never_fine(self):
        with mock.patch.object(audit, "_run", return_value=(-1, "", "")), \
                mock.patch.object(audit, "_read", return_value=None):
            for check in (audit.encryption, audit.updates, audit.special_files, audit.kernel):
                self.assertNotIn("ok", keys(check(False)).values(), check.__name__)
            self.assertEqual(keys(audit.ports(False, True)), {"ports_unknown": "unknown"})

    def test_without_root_the_accounts_stay_open(self):
        self.assertEqual(keys(audit.accounts(False)).get("accounts_root"), "unknown")


class SpecialFiles(unittest.TestCase):
    def test_root_program_that_anyone_can_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp, "tool")
            f.touch()
            f.chmod(0o4777)
            real = audit._run

            def run(*cmd):
                if cmd[0] != "find":
                    return 0, "", ""
                return real(*(tmp if x == "/usr" else x for x in cmd if x not in ("/opt", "/etc")))
            with mock.patch.object(audit, "_run", run):
                self.assertEqual(keys(audit.special_files(False)), {"files_open": "bad"})


class Texts(unittest.TestCase):
    def test_every_finding_is_explained(self):
        src = Path(audit.__file__).read_text(encoding="utf-8")
        found = set(re.findall(r'F\("(\w+)", "(\w+)"', src))
        self.assertGreater(len(found), 25)
        for lang in i18n.LANGS:
            texts = json.loads((Path(i18n.__file__).parent / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
            for level, key in found:
                self.assertIn(f"audit.{key}", texts)
                if level in ("bad", "warn"):
                    self.assertIn(f"audit.{key}.fix", texts, lang)


if __name__ == "__main__":
    unittest.main()

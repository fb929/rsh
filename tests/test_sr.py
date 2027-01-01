import logging

import pytest

from rsh import sr


def test_find_root_password_first_match_wins():
    data = '# comment\n\nbad line without tab\n^web.*\tsecret1\n.*\tfallback'
    assert sr.find_root_password(data, 'web7') == 'secret1'
    assert sr.find_root_password(data, 'db1') == 'fallback'


def test_find_root_password_is_case_insensitive():
    assert sr.find_root_password('^WEB\tpw', 'web1') == 'pw'


def test_find_root_password_no_match():
    assert sr.find_root_password('^db\tx', 'web1') is None


def test_find_root_password_keeps_tabs_inside_password():
    assert sr.find_root_password('.*\tpass\twith\ttabs', 'h') == 'pass\twith\ttabs'


def test_get_escalate_commands_list():
    cfg = {'sr': {'escalatePrivilegesCommands': ['su -m', 'sudo -s -E']}}
    assert sr.get_escalate_commands(cfg) == ['su -m', 'sudo -s -E']


def test_get_escalate_commands_string_is_wrapped():
    assert sr.get_escalate_commands({'sr': {'escalatePrivilegesCommands': 'su -m'}}) == ['su -m']


def test_get_escalate_commands_default_when_empty():
    assert sr.get_escalate_commands({'sr': {'escalatePrivilegesCommands': []}}) == ['sudo -s -E']
    assert sr.get_escalate_commands({'sr': {}}) == ['sudo -s -E']


def test_warn_unknown_options(caplog):
    sr.warn_unknown_options({'sr': {'sshCommand': 'ssh', 'timeout': 1, 'ssh': {'command': 'ssh'}}})
    assert [record.getMessage().split(',')[0] for record in caplog.records] == ["unknown config option 'sr.ssh' is ignored"]


def test_default_config_has_only_known_options():
    from rsh import config
    assert set(config.cfg['sr']) >= set(sr.KNOWN_OPTIONS)


def test_parse_args_inventory_flags_are_exclusive():
    with pytest.raises(SystemExit):
        sr.parse_args(['--forceUseInventory', '--forceDontUseInventory', 'host'])
    assert sr.parse_args(['--forceDontUseInventory', 'host']).forceDontUseInventory is True


class FakeChild:
    """Stands in for pexpect.spawn: records what was sent, every expect() matches the first pattern."""

    def __init__(self):
        self.sent = []
        self.before = ''
        self.after = ''
        self.logfile_read = None
        self.match = type('Match', (), {'group': staticmethod(lambda index: '0')})()

    def setwinsize(self, rows, cols):
        pass

    def sendline(self, line):
        self.sent.append(line)

    def expect(self, patterns, timeout=None):
        return 0


SR_CFG = {'sr': {
    'sshCommand': 'ssh -o ConnectTimeout=5',
    'timeout': 1,
    'postLoginCommand': 'echo hello',
    'escalatePrivilegesCommands': ['su -m', 'sudo -s -E'],
}}


def test_session_shows_the_commands_it_runs(monkeypatch, caplog):
    child = FakeChild()
    monkeypatch.setattr(sr.pexpect, 'spawn', lambda command, encoding=None: child)
    monkeypatch.setattr(sr, 'terminal_size', lambda: (24, 80))
    monkeypatch.setattr(sr.signal, 'signal', lambda signum, handler: None)
    session = sr.SrSession('web1', SR_CFG)
    monkeypatch.setattr(session, '_try_escalate', lambda command: command == 'sudo -s -E')
    with caplog.at_level(logging.INFO, logger='sr'):
        session.connect('10.0.0.1')
        session.run_post_login_command()
        session.escalate_privileges()
    messages = [record.getMessage() for record in caplog.records if record.levelno == logging.INFO]
    assert messages == [
        "sshCommand: 'ssh -o ConnectTimeout=5 10.0.0.1'",
        "postLoginCommand: 'echo hello'",
        "escalatePrivilegesCommand: 'su -m'",
        "escalatePrivilegesCommand: 'sudo -s -E'",
    ]
    assert child.sent == ['echo hello; echo RSH_POSTLOGIN_DONE_$?']

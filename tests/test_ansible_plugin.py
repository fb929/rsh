import pytest

from rsh.build_inventory import build_inventory
from rsh.plugins.ansible import (
    AnsibleData,
    AnsibleInventory,
    InventoryParseError,
    expand_host_pattern,
    parse_text,
    split_port,
)

INI = """
# comment
; another comment
lonely.example.com

[web]
web[01:03].example.com ansible_host=10.0.0.[1:3] # trailing comment
web-extra:2222 ansible_user=deploy

[db]
db-[a:b] ansible_host='10.0.1.1'

[prod:children]
web
db

[prod:vars]
ansible_user = admin
env=prod

[all:vars]
ansible_port=22
"""

YAML = """
all:
  vars:
    ansible_port: 22
  hosts:
    lonely.example.com:
  children:
    prod:
      vars:
        ansible_user: admin
        secret: !vault |
          $ANSIBLE_VAULT;1.1;AES256
          6162636465
      children:
        web:
          hosts:
            web[01:02].example.com:
            web-extra:
              ansible_host: 10.0.0.9
              ansible_user: deploy
        db:
          hosts:
            db-a: {ansible_host: 10.0.1.1}
"""


def parse(text, path=''):
    data = AnsibleData()
    parse_text(text, data, path)
    return data


def plugin(tmp_path, texts, **settings):
    paths = []
    for name, text in texts.items():
        path = tmp_path / name
        path.write_text(text)
        paths.append(str(path))
    settings.setdefault('files', paths)
    return AnsibleInventory({'inventory': {'ansible': settings}})


def test_expand_host_pattern():
    assert expand_host_pattern('web') == ['web']
    assert expand_host_pattern('web[01:03].x') == ['web01.x', 'web02.x', 'web03.x']
    assert expand_host_pattern('n[1:5:2]') == ['n1', 'n3', 'n5']
    assert expand_host_pattern('db-[a:c]') == ['db-a', 'db-b', 'db-c']
    assert expand_host_pattern('r[1:2]-[a:b]') == ['r1-a', 'r1-b', 'r2-a', 'r2-b']
    assert expand_host_pattern('[2001:db8::1]') == ['[2001:db8::1]']  # not a range


def test_split_port():
    assert split_port('host:2222') == ('host', '2222')
    assert split_port('web[01:03]:2222') == ('web[01:03]', '2222')
    assert split_port('web[01:03]') == ('web[01:03]', None)
    assert split_port('2001:db8::1') == ('2001:db8::1', None)


def test_parse_ini_hosts_groups_and_vars():
    data = parse(INI)
    assert list(data.hosts) == ['lonely.example.com', 'web01.example.com', 'web02.example.com', 'web03.example.com',
                                'web-extra', 'db-a', 'db-b']
    assert data.groups['ungrouped']['hosts'] == ['lonely.example.com']
    assert data.groups['prod']['children'] == ['web', 'db']
    assert data.host_groups('web01.example.com') == ['prod', 'web']
    # the range in a host var is not expanded, like in ansible
    assert data.host_vars('web01.example.com') == {'ansible_port': '22', 'ansible_user': 'admin', 'env': 'prod',
                                                   'ansible_host': '10.0.0.[1:3]'}
    # host vars win over group vars, 'host:port' sets ansible_port
    assert data.host_vars('web-extra')['ansible_user'] == 'deploy'
    assert data.host_vars('web-extra')['ansible_port'] == '2222'
    assert data.host_vars('db-a')['ansible_host'] == '10.0.1.1'
    assert data.host_vars('lonely.example.com') == {'ansible_port': '22'}


def test_parse_yaml_hosts_groups_and_vars():
    data = parse(YAML, 'hosts.yml')
    assert set(data.hosts) == {'lonely.example.com', 'web01.example.com', 'web02.example.com', 'web-extra', 'db-a'}
    assert data.host_groups('db-a') == ['all', 'prod', 'db']
    assert data.host_groups('lonely.example.com') == ['all']
    variables = data.host_vars('web-extra')
    assert variables['ansible_host'] == '10.0.0.9'
    assert variables['ansible_user'] == 'deploy'
    assert variables['ansible_port'] == 22
    assert variables['secret'].startswith('$ANSIBLE_VAULT')  # !vault is loaded as plain text, not an error


def test_format_is_detected_without_extension():
    assert set(parse(YAML, 'hosts').hosts) == set(parse(YAML, 'hosts.yaml').hosts)
    assert list(parse('[web]\nweb1\n', 'hosts').hosts) == ['web1']
    assert list(parse('web1\n', 'hosts').hosts) == ['web1']
    assert parse('', 'hosts').hosts == {}


def test_yaml_accepts_lists_and_survives_children_cycles():
    data = parse('a:\n  hosts: [h1, h2]\n  children:\n    b:\n      children:\n        a:\n')
    assert list(data.hosts) == ['h1', 'h2']
    assert data.host_groups('h1') == ['b', 'a']


@pytest.mark.parametrize('text, path', [
    ('[web:wrong]\nhost\n', 'hosts.ini'),
    ('[web:vars]\nno_equals_sign\n', 'hosts.ini'),
    ('[web]\nhost not_a_var\n', 'hosts.ini'),
    ('- just\n- a list\n', 'hosts.yaml'),
    ('web: [h1\n', 'hosts.yaml'),
    ('web: just-a-string\n', 'hosts.yaml'),
])
def test_broken_files_raise(text, path):
    with pytest.raises(InventoryParseError):
        parse(text, path)


def test_fetch_records(tmp_path):
    records = {r['host']: r for r in plugin(tmp_path, {'hosts.ini': INI}, hostInfoFields=['ansible_user', 'env']).fetch()}
    assert records['web-extra'] == {'host': 'web-extra', 'ansible_host': 'web-extra', 'ansible_user': 'deploy',
                                    'env': 'prod', 'tags': [], 'groups': ['prod', 'web']}
    assert records['db-a']['ansible_host'] == '10.0.1.1'
    assert records['lonely.example.com']['groups'] == []  # 'ungrouped' and 'all' are not exported
    assert 'ansible_port' not in records['db-a']  # only the requested vars are copied


def test_instances_info_ssh_host_suffix_and_prefix(tmp_path):
    files = {'hosts.yml': YAML}
    by_name = {i['host']: i for i in plugin(tmp_path, files, sshHostField='ansible_host').instances_info()}
    assert by_name['db-a']['sshHost'] == '10.0.1.1'
    assert by_name['web01.example.com']['sshHost'] == 'web01.example.com'  # no ansible_host -> the name
    assert by_name['db-a']['rshInventoryModule'] == 'ansible'

    suffixed = plugin(tmp_path, files, sshHostField='host', nameSuffix='.ans', groupPrefix='ansible_').instances_info()
    by_name = {i['host']: i for i in suffixed}
    assert by_name['db-a.ans']['sshHost'] == 'db-a.ans'
    assert by_name['db-a.ans']['groups'] == ['ansible_prod', 'ansible_db']


def test_templated_ansible_host_falls_back_to_name(tmp_path):
    files = {'hosts.yml': 'web:\n  hosts:\n    web1: {ansible_host: "{{ lookup(\'env\', \'IP\') }}"}\n'}
    [info] = plugin(tmp_path, files, sshHostField='ansible_host').instances_info()
    assert info['sshHost'] == 'web1'


def test_files_are_merged_from_directories_and_globs(tmp_path):
    directory = tmp_path / 'inventory'
    directory.mkdir()
    (directory / '01-static.ini').write_text('[web]\nweb1 ansible_host=10.0.0.1\n')
    (directory / '02-more.yml').write_text('web:\n  hosts:\n    web2:\ndb:\n  hosts:\n    web1:\n')
    (directory / 'ansible.cfg').write_text('[defaults]\nforks = 10\n')
    (directory / '.hidden').write_text('[x]\nhidden\n')
    (directory / 'dynamic.py').write_text('#!/usr/bin/env python3\nprint("{}")\n')
    (directory / 'group_vars').mkdir()
    (tmp_path / 'extra-a.ini').write_text('[extra]\nweb3\n')

    plug = plugin(tmp_path, {}, files=[str(directory), str(tmp_path / 'extra-*.ini')])
    by_name = {r['host']: r for r in plug.fetch()}
    assert sorted(by_name) == ['web1', 'web2', 'web3']
    assert by_name['web1']['groups'] == ['db', 'web']
    assert by_name['web1']['ansible_host'] == '10.0.0.1'

    assert [r['host'] for r in plugin(tmp_path, {}, files=str(tmp_path / 'extra-a.ini')).fetch()] == ['web3']  # a single string


def test_missing_or_broken_file_exits(tmp_path):
    with pytest.raises(SystemExit):
        list(plugin(tmp_path, {}, files=[str(tmp_path / 'nope.ini')]).fetch())
    with pytest.raises(SystemExit):
        list(plugin(tmp_path, {'bad.yaml': '- a list\n'}).fetch())


def test_build_inventory_from_ansible_records(tmp_path):
    cfg = {'inventory': {'ansible': {'files': [], 'sshHostField': 'ansible_host', 'hostInfoFields': ['ansible_user']}}}
    path = tmp_path / 'hosts.ini'
    path.write_text(INI)
    cfg['inventory']['ansible']['files'].append(str(path))
    inventory = build_inventory(AnsibleInventory(cfg).instances_info(), cfg)
    assert inventory['hosts']['db-a'] == {'sshHost': '10.0.1.1', 'ansible_user': 'admin'}
    assert inventory['hosts']['lonely.example.com'] == {'sshHost': 'lonely.example.com', 'ansible_user': 'unknown'}
    assert inventory['groups'] == {
        'db': ['db-a', 'db-b'],
        'prod': ['db-a', 'db-b', 'web-extra', 'web01.example.com', 'web02.example.com', 'web03.example.com'],
        'web': ['web-extra', 'web01.example.com', 'web02.example.com', 'web03.example.com'],
    }  # no dc_* groups: ansible records have no datacenter

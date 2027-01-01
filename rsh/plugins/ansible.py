# -*- coding: utf-8 -*-
"""Ansible inventory files plugin.

Reads static ansible inventories in INI or YAML format, without needing ansible itself.
Ansible groups become rsh groups under their own names, optionally prefixed with
'groupPrefix' (a host is also a member of every parent group); 'all' and 'ungrouped'
are not exported. Records carry no 'dc' and no tags, so no dc_*/tag_* groups are made.

Supported: [group], [group:children], [group:vars], host ranges (web[01:10], db-[a:c]),
'host:port', inline host vars, nested YAML groups, vars inherited from parent groups.
Not supported: dynamic inventory scripts/plugins, group_vars/ and host_vars/ directories.
"""

import glob
import os
import re
import shlex
import sys

import yaml

from .base import InventoryPlugin

SKIPPED_GROUPS = ('all', 'ungrouped')
YAML_SUFFIXES = ('.yaml', '.yml', '.json')
IGNORED_SUFFIXES = ('~', '.orig', '.bak', '.cfg', '.retry', '.pyc', '.pyo', '.swp')
RANGE_RE = re.compile(r'\[([^\[\]:]+):([^\[\]:]+)(?::(\d+))?\]')
SECTION_RE = re.compile(r'^\[([^\]:]+)(?::(\w+))?\]\s*(?:[#;].*)?$')


class InventoryParseError(ValueError):
    pass


class AnsibleYamlLoader(yaml.SafeLoader):
    """SafeLoader that tolerates ansible tags (!vault, !unsafe): tagged values are loaded as plain data."""


def _construct_tagged(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_mapping(node, deep=True)


AnsibleYamlLoader.add_multi_constructor('!', _construct_tagged)


def _range_values(start, end, step):
    """Values of one [start:end:step] range, or None when it is not a valid ansible range."""
    if step < 1:
        return None
    if start.isdigit() and end.isdigit():
        width = len(start) if len(start) > 1 and start.startswith('0') else 0
        return [str(number).zfill(width) for number in range(int(start), int(end) + 1, step)]
    if len(start) == 1 and len(end) == 1 and start.isalpha() and end.isalpha():
        return [chr(code) for code in range(ord(start), ord(end) + 1, step)]
    return None


def expand_host_pattern(pattern):
    """'web[01:03].x' -> ['web01.x', 'web02.x', 'web03.x']; a name without ranges is returned as is."""
    for match in RANGE_RE.finditer(pattern):
        values = _range_values(match.group(1), match.group(2), int(match.group(3) or 1))
        if values is None:
            continue
        head, tail = pattern[:match.start()], pattern[match.end():]
        return [head + value + rest for value in values for rest in expand_host_pattern(tail)]
    return [pattern]


def split_port(token):
    """'host:2222' -> ('host', '2222'); ranges and bare IPv6 addresses are left alone."""
    if RANGE_RE.sub('', token).count(':') == 1:
        match = re.match(r'^(.+):(\d+)$', token)
        if match:
            return match.group(1), match.group(2)
    return token, None


def _unquote(value):
    if len(value) >= 2 and value[0] == value[-1] and value[0] in '\'"':
        return value[1:-1]
    return value


class AnsibleData:
    """Hosts and groups merged from every parsed inventory file."""

    def __init__(self):
        self.hosts = {}     # name -> host vars
        self.groups = {}    # name -> {'hosts': [...], 'children': [...], 'vars': {...}}
        self._direct = {}   # host -> groups it is listed in
        self._ancestry = {} # group -> {group or ancestor: distance}, see group_ancestry()

    def group(self, name):
        return self.groups.setdefault(name, {'hosts': [], 'children': [], 'vars': {}})

    def add_host(self, pattern, group, variables=None):
        members = self.group(group)['hosts']
        for name in expand_host_pattern(str(pattern)):
            self.hosts.setdefault(name, {}).update(variables or {})
            direct = self._direct.setdefault(name, [])
            if group not in direct:
                direct.append(group)
                members.append(name)

    def add_child(self, parent, child):
        self.group(child)
        children = self.group(parent)['children']
        if child not in children:
            children.append(child)
            self._ancestry = {}

    def group_ancestry(self, group):
        """{name: distance} for the group itself (0) and all of its parent groups."""
        if not self._ancestry:
            parents = {}
            for name, body in self.groups.items():
                for child in body['children']:
                    parents.setdefault(child, []).append(name)

            def visit(name, depth, trail, depths):
                if name in trail:  # children cycle
                    return
                depths[name] = max(depths.get(name, 0), depth)
                for parent in parents.get(name, []):
                    visit(parent, depth + 1, trail + (name,), depths)

            for name in self.groups:
                depths = {}
                visit(name, 0, (), depths)
                self._ancestry[name] = depths
        return self._ancestry[group]

    def host_groups(self, host):
        """Groups the host belongs to, directly or through parent groups; parents come first."""
        depths = {}
        for group in self._direct.get(host, []):
            for name, depth in self.group_ancestry(group).items():
                depths[name] = max(depths.get(name, 0), depth)
        return sorted(depths, key=lambda name: (-depths[name], name))

    def host_vars(self, host):
        """Effective vars: 'all' < parent groups < child groups < the host's own vars."""
        variables = dict(self.groups.get('all', {}).get('vars', {}))
        for name in self.host_groups(host):
            if name != 'all':
                variables.update(self.groups[name]['vars'])
        variables.update(self.hosts.get(host, {}))
        return variables


def parse_ini(text, data):
    group, kind = 'ungrouped', 'hosts'
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line[0] in '#;':
            continue
        section = SECTION_RE.match(line)
        if section:
            group, kind = section.group(1).strip(), section.group(2) or 'hosts'
            if kind not in ('hosts', 'children', 'vars'):
                raise InventoryParseError("line %d: unknown section type '%s'" % (number, kind))
            data.group(group)
            continue
        if kind == 'vars':
            key, separator, value = line.partition('=')
            if not separator:
                raise InventoryParseError("line %d: expected key=value, got '%s'" % (number, line))
            data.group(group)['vars'][key.strip()] = _unquote(value.strip())
            continue
        try:
            tokens = shlex.split(line, comments=True)
        except ValueError as e:
            raise InventoryParseError("line %d: %s" % (number, e))
        if not tokens:
            continue
        if kind == 'children':
            data.add_child(group, tokens[0])
            continue
        pattern, port = split_port(tokens[0])
        variables = {}
        if port:
            variables['ansible_port'] = port
        for token in tokens[1:]:
            key, separator, value = token.partition('=')
            if not separator:
                raise InventoryParseError("line %d: expected key=value, got '%s'" % (number, token))
            variables[key] = value
        data.add_host(pattern, group, variables)


def _as_mapping(value, what):
    """hosts/children are mappings in ansible; a list or a single name is accepted too."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, (list, tuple)):
        return {item: None for item in value}
    if isinstance(value, str):
        return {value: None}
    raise InventoryParseError("'%s' must be a mapping, got %s" % (what, type(value).__name__))


def _parse_yaml_group(name, body, data, trail=()):
    group = data.group(name)
    if body is None or name in trail:
        return
    if not isinstance(body, dict):
        raise InventoryParseError("group '%s' must be a mapping, got %s" % (name, type(body).__name__))
    for host, variables in _as_mapping(body.get('hosts'), name + '.hosts').items():
        data.add_host(host, name, variables if isinstance(variables, dict) else None)
    variables = body.get('vars')
    if isinstance(variables, dict):
        group['vars'].update(variables)
    for child, child_body in _as_mapping(body.get('children'), name + '.children').items():
        data.add_child(name, str(child))
        _parse_yaml_group(str(child), child_body, data, trail + (name,))


def parse_yaml(tree, data):
    if not isinstance(tree, dict):
        raise InventoryParseError("top level must be a mapping of groups, got %s" % type(tree).__name__)
    for name, body in tree.items():
        _parse_yaml_group(str(name), body, data)


def parse_text(text, data, path=''):
    """Parse one inventory file: YAML by extension, otherwise YAML when it loads as a mapping, else INI."""
    if not text.strip():
        return
    if path.lower().endswith(YAML_SUFFIXES):
        try:
            tree = yaml.load(text, Loader=AnsibleYamlLoader)
        except yaml.YAMLError as e:
            raise InventoryParseError(str(e))
        return parse_yaml(tree, data)
    try:
        tree = yaml.load(text, Loader=AnsibleYamlLoader)
    except yaml.YAMLError:
        tree = None
    if isinstance(tree, dict):
        return parse_yaml(tree, data)
    return parse_ini(text, data)


class AnsibleInventory(InventoryPlugin):
    config_key = 'ansible'
    hosting = 'ansible'

    def paths(self):
        """Inventory files to read: 'files' entries with ~, env vars and globs expanded; directories are listed (not recursively)."""
        configured = self.settings.get('files') or []
        if isinstance(configured, str):
            configured = [configured]
        paths = []
        for entry in configured:
            expanded = os.path.expandvars(os.path.expanduser(str(entry)))
            for path in sorted(glob.glob(expanded)) or [expanded]:
                if os.path.isdir(path):
                    for name in sorted(os.listdir(path)):
                        full = os.path.join(path, name)
                        if name.startswith('.') or name.endswith(IGNORED_SUFFIXES) or not os.path.isfile(full):
                            continue
                        paths.append(full)
                elif os.path.isfile(path):
                    paths.append(path)
                else:
                    self.logger.error("ansible inventory '%s' not found", path)
                    sys.exit(1)
        return paths

    def load(self):
        data = AnsibleData()
        for path in self.paths():
            self.logger.debug("reading '%s'", path)
            try:
                with open(path, 'r') as f:
                    text = f.read()
                if text.startswith('#!'):
                    self.logger.warning("skipping '%s': dynamic inventory scripts are not supported", path)
                    continue
                parse_text(text, data, path)
            except (OSError, UnicodeDecodeError, InventoryParseError) as e:
                self.logger.error("failed parse ansible inventory '%s': %s", path, e)
                sys.exit(1)
        return data

    def fetch(self):
        data = self.load()
        prefix = self.settings.get('groupPrefix') or ''
        # only the requested vars are copied: host vars may hold secrets (ansible_password etc.)
        fields = set(self.settings.get('hostInfoFields', [])) | {self.settings.get('sshHostField', 'host'), 'ansible_host'}
        for name in data.hosts:
            variables = data.host_vars(name)
            record = {field: variables[field] for field in fields if field in variables}
            address = record.get('ansible_host')
            if not address or '{{' in str(address):
                # no ansible_host (or an unrendered jinja template): the host is reached by its name
                record['ansible_host'] = name
            record.update({
                'host': name,
                'tags': [],
                'groups': [prefix + group for group in data.host_groups(name) if group not in SKIPPED_GROUPS],
            })
            yield record

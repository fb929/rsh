# rsh
scripts for auto login and parallel/successively execute command on linux servers

## description
* sr - server root
  login over ssh and escalate privileges
* sExec - successively execute command on servers list or group
* pExec - parallel execute command on servers list or group

## install
```
pip install rsh-tools
```
installs the commands `sr`, `sExec`, `pExec`, `rshInventory` and `rshCompgen`.
with the OVH inventory plugin: `pip install 'rsh-tools[ovh]'`

### install into a venv in the home directory
keeps rsh and its dependencies out of the system python:
```
python3 -m venv ~/.venv/rsh
~/.venv/rsh/bin/pip install rsh-tools
```
add the venv `bin` directory to `PATH` in `~/.bashrc`, so the commands are found:
```
export PATH="$HOME/.venv/rsh/bin:$PATH"
```
upgrade later with `~/.venv/rsh/bin/pip install --upgrade rsh-tools`

### bash completion
for hosts and groups — add to `~/.bashrc` (after the `PATH` line when rsh is installed into a venv):
```
eval "$(rshCompgen completion)"
```

### development
```
git clone https://github.com/fb929/rsh && cd rsh
make dev     # pip install --editable '.[dev,ovh]'
make test    # pytest
```
the editable install puts the real commands on PATH, so the checkout is what runs.

### release
bump `__version__` in `rsh/__init__.py` ([semver](https://semver.org)), then tag and push:
```
git tag v3.0.0 && git push origin v3.0.0
```
the release workflow checks that the tag matches `__version__`, builds sdist + wheel,
uploads them to PyPI (secret `PYPI_API_TOKEN`) and attaches them to the GitHub release.

## configure
### (optional) passwords file for "su" mode
* create encrypt file .pass.gpg
* add passwords in format:
  ```
  <hostname regex>\t<root password>
  ```

  example
  ```
  .*	myRootPasswd
  ```
* configure ~/.rsh.yaml
  ```
  sr:
    escalatePrivilegesCommands:
      - 'su -m'
      - 'sudo -s -E'
  ```
  commands are tried on the host in the listed order; the first one that gives a root shell wins,
  if none of them succeeds `sr` exits with an error.

### sr options
all `sr` options in ~/.rsh.yaml, with their defaults:
  ```
  sr:
    sshCommand: 'ssh -Y -o ConnectTimeout=5 -o StrictHostKeyChecking=no'   # the host is appended to this command
    escalatePrivilegesCommands: []    # tried in the listed order; when empty, 'sudo -s -E' is used
    postLoginCommand: null            # command run on the host after login, before escalating privileges
    timeout: 120                      # seconds to wait for the host to answer
    useInventorySshHost: true         # connect to sshHost from the inventory instead of the given name
  ```
`sr` prints `sshCommand`, `postLoginCommand` and every tried escalation command before running them (log level `info`).
an unknown option under `sr` is ignored with a warning

### inventory plugins
`rshInventory` builds `~/inventory.yaml` from the enabled plugins.
plugins are configured in ~/.rsh.yaml under the `inventory` key, one section per plugin: `aws`, `gce`, `ovh`, `ansible`.
all plugins are disabled by default, enable the ones you need with `enable: true`:
  ```
  inventory:
    aws:
      enable: true
    ansible:
      enable: true
      files:
        - ~/ansible/hosts.yml
  ```

### aws inventory plugin
* install package [aws-cli](https://github.com/aws/aws-cli)
* configure ~/.aws/credentials
* configure ~/.rsh.yaml
  ```
  inventory:
    aws:
      enable: true
  ```

### ovh inventory plugin
* `pip install 'rsh-tools[ovh]'`
* configure ~/.rsh.yaml
  ```
  inventory:
    ovh:
      enable: true
      api:
        endpoint: ovh-ca
        application_key: xxx
        application_secret: yyy
        consumer_key: xxx
  ```
  [create api tokens](https://help.ovhcloud.com/csm/en-api-getting-started-ovhcloud-api?id=kb_article_view&sysparm_article=KB0042777)

### gce inventory plugin
* install and setup [gcloud cli](https://cloud.google.com/sdk/docs/install)
* configure ~/.rsh.yaml
  ```
  inventory:
    gce:
      enable: true
  ```

### ansible inventory plugin
builds the inventory from static ansible inventory files, `ini` or `yaml`; ansible itself is not required.
* configure ~/.rsh.yaml
  ```
  inventory:
    ansible:
      enable: true
      files:                            # files, directories (not recursive) or globs
        - ~/ansible/inventories/prod
        - ~/ansible/hosts*.ini
      sshHostField: ansible_host        # default; the host name is used when a host has no ansible_host
      hostInfoFields:                   # optional: ansible vars to copy into inventory.yaml
        - ansible_user
      groupPrefix: ''                   # optional prefix for group names, e.g. 'ansible_'
  ```
* ansible groups become rsh groups under their own names, a host is also a member of every parent group;
  `all` and `ungrouped` are not exported
* the format is detected by extension (`.yaml`, `.yml`, `.json` - yaml), files without a known extension are probed: yaml mapping, otherwise ini
* supported: `[group]`, `[group:children]`, `[group:vars]`, host ranges (`web[01:10]`, `db-[a:c]`), `host:port`,
  inline host vars, nested yaml groups, vars inherited from parent groups
* not supported: dynamic inventory scripts and plugins, `group_vars/` and `host_vars/` directories, jinja templates in vars

### all configuration options
see the defaults in [rsh/config.py](rsh/config.py); `~/.rsh.yaml` (and `/etc/rsh/config.yaml`, `./.config.yaml`) are deep-merged over them

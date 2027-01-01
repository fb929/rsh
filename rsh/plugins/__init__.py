# -*- coding: utf-8 -*-
"""Inventory plugin registry: config section name -> plugin class."""

from .ansible import AnsibleInventory
from .aws import AwsInventory
from .gce import GceInventory
from .ovh import OvhInventory

PLUGINS = {
    plugin.config_key: plugin
    for plugin in (AwsInventory, GceInventory, OvhInventory, AnsibleInventory)
}

__all__ = ['PLUGINS', 'AnsibleInventory', 'AwsInventory', 'GceInventory', 'OvhInventory']

"""Fixture tests for local/generator/g1_rules.py: one passing and one failing case per rule."""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import g1_rules  # noqa: E402

WIRE = {
    'demo': {
        'attributes': {
            'demoenabled': {'syntax': 'HmEnabledStatus', 'type': 'boolean'},
            'demomode': {'syntax': 'INTEGER', 'type': 'integer',
                         'sources': {'snmp': {'read': {'field': 'demoMode'},
                                              'value_map': 'demomode_mib'}}},
            'demostate': {'syntax': 'INTEGER', 'type': 'integer',
                          'sources': {'snmp': {'read': {'field': 'demoState'}}}},
            'demoname': {'syntax': 'DisplayString', 'type': 'string'},
        },
        'value_maps': {'demomode_mib': {'1': 'on', '2': 'off'}},
    },
}
MIBS = (
    {'demomode': 'SYNTAX INTEGER { on(1), off(2) }',
     'demostate': 'SYNTAX INTEGER { idle(1), busy(2), down(3) }'},
    {'HmEnabledStatus': 'SYNTAX INTEGER { enable(1), disable(2) }'},
)


def base():
    return {
        'version': '2.9.0', 'feature': 'demo', 'description': 'demo',
        'methods': {
            'get_demo': {'type': 'dict', 'primary_key': 'name', 'key_map': 'ifindex',
                         'defaults': {'name': '', 'enabled': False, 'mode': 'on',
                                      'state': 'idle', 'rows': {}},
                         'sub_tables': {'rows': {'primary_key': 'name',
                                                 'field_map': {'name': 'name', 'state': 'state'},
                                                 'defaults': {'name': '', 'state': 'idle'}}}},
            'set_demo': {'type': 'upsert', 'fields': ['enabled']},
            'create_demo': {'type': 'create', 'row_status': 'row_status', 'index_key': 'name'},
            'delete_demo': {'type': 'delete', 'row_status': 'row_status', 'index_key': 'name'},
        },
        'attributes': {
            'name': {'wire': 'demoname', 'source': 'demo'},
            'enabled': {'wire': 'demoenabled', 'source': 'demo'},
            'mode': {'wire': 'demomode', 'source': 'demo'},
            'state': {'wire': 'demostate', 'source': 'demo'},
            'row_status': {'wire': 'demostate', 'source': 'demo', 'access': 'crud'},
        },
    }


def rules_hit(schema, fname='demo.yaml', mibs=MIBS):
    return {f['rule'] for f in g1_rules.check_schema(fname, schema, WIRE, mibs)}


def m(s, name):
    return s['methods'][name]


BREAKS = {}


def breaks(rule):
    def deco(fn):
        BREAKS[rule] = fn
        return fn
    return deco


@breaks('top_required_keys')
def _(s):
    del s['version']


@breaks('top_known_keys')
def _(s):
    s['extra'] = 1


@breaks('top_description_present')
def _(s):
    del s['description']


@breaks('method_type_declared')
def _(s):
    m(s, 'get_demo')['type'] = 'blob'


@breaks('method_known_keys')
def _(s):
    m(s, 'get_demo')['colour'] = 'red'


@breaks('method_verb_matches_type')
def _(s):
    s['methods']['activate_demo'] = {'type': 'upsert'}


@breaks('read_has_defaults')
def _(s):
    del m(s, 'get_demo')['defaults']


@breaks('defaults_keys_are_attributes')
def _(s):
    m(s, 'get_demo')['defaults']['stratum'] = 0


@breaks('dict_placeholder_declared')
def _(s):
    m(s, 'get_demo')['defaults']['ports'] = {}


@breaks('upsert_has_no_defaults')
def _(s):
    m(s, 'set_demo')['defaults'] = {'enabled': False}


@breaks('crud_row_status')
def _(s):
    del m(s, 'create_demo')['row_status']


@breaks('crud_index_declared')
def _(s):
    del m(s, 'create_demo')['index_key']
    del m(s, 'delete_demo')['index_key']


@breaks('key_map_needs_primary_key')
def _(s):
    del m(s, 'get_demo')['primary_key']


@breaks('primary_key_is_attribute')
def _(s):
    m(s, 'get_demo')['primary_key'] = 'ghost'


@breaks('sub_table_required_keys')
def _(s):
    del m(s, 'get_demo')['sub_tables']['rows']['field_map']


@breaks('sub_table_known_keys')
def _(s):
    m(s, 'get_demo')['sub_tables']['rows']['colour'] = 1


@breaks('sub_table_matches_defaults')
def _(s):
    del m(s, 'get_demo')['defaults']['rows']


@breaks('sub_table_targets_exist')
def _(s):
    m(s, 'get_demo')['sub_tables']['rows']['field_map']['state'] = 'ghost'


@breaks('linked_tables_shape')
def _(s):
    m(s, 'create_demo')['linked_tables'] = [{'row_status': 'row_status'}]


@breaks('attribute_known_keys')
def _(s):
    s['attributes']['name']['colour'] = 1


@breaks('wire_source_paired')
def _(s):
    del s['attributes']['name']['source']


@breaks('device_attrs_have_wire')
def _(s):
    s['attributes']['loose'] = {'regex': 'x'}


@breaks('setter_attrs_have_wire')
def _(s):
    s['attributes']['enabled'] = {'regex': 'x'}


@breaks('transform_refs_exist')
def _(s):
    s['attributes']['derived'] = {'compute': {'from': ['ghost'], 'expr': 'ghost'}}


@breaks('attr_enum_values')
def _(s):
    s['attributes']['row_status']['access'] = 'rw'


@breaks('value_map_not_for_booleans')
def _(s):
    s['attributes']['enabled']['value_map'] = {'1': True, '2': False}


@breaks('keys_from_device_not_napalm')
def _(s):
    m(s, 'get_demo')['defaults']['is_up'] = False
    s['attributes']['is_up'] = {'wire': 'demoenabled', 'source': 'demo'}


@breaks('no_consumer_nesting')
def _(s):
    m(s, 'get_demo')['defaults']['physical_channels'] = {}
    m(s, 'get_demo')['sub_tables']['physical_channels'] = {
        'primary_key': 'name', 'field_map': {'name': 'name'}}


@breaks('no_consumer_value_derivation')
def _(s):
    m(s, 'get_demo')['defaults']['static'] = False
    s['attributes']['static'] = {'wire': 'demoenabled', 'source': 'demo'}


@breaks('napalm_method_with_napalm_keys')
def _(s):
    s['methods']['get_interfaces'] = {'type': 'dict', 'defaults': {'is_up': False}}
    s['attributes']['is_up'] = {'wire': 'demoenabled', 'source': 'demo'}


@breaks('enum_values_are_mib_labels')
def _(s):
    m(s, 'get_demo')['defaults']['state'] = 'sleeping'


@breaks('schema_default_is_mib_label')
def _(s):
    m(s, 'create_demo')['defaults'] = {'state': 1}


@breaks('two_value_kinds_map_to_bool')
def _(s):
    m(s, 'get_demo')['defaults']['mode'] = False


@breaks('no_g1_intent_aliases')
def _(s):
    m(s, 'set_demo')['aliases'] = {'on': True}


@breaks('caller_flags_not_fields')
def _(s):
    m(s, 'set_demo')['fields'] = ['enabled', 'validate']


def test_base_fixture_passes_every_rule():
    assert rules_hit(base()) == set()


def test_every_rule_has_a_breaking_fixture():
    assert set(BREAKS) == set(g1_rules.RULES)


@pytest.mark.parametrize('rule', sorted(BREAKS))
def test_breaking_fixture_fails_its_rule(rule):
    s = copy.deepcopy(base())
    BREAKS[rule](s)
    assert rule in rules_hit(s)


def test_vlan_ports_utf_is_flagged():
    s = base()
    s['methods']['get_vlans'] = {'type': 'dict', 'defaults': {'ports': {}}}
    s['attributes']['ports'] = {'compute': {'from': ['name'], 'expr': 'name'}}
    assert 'no_consumer_value_derivation' in rules_hit(s, 'vlan.yaml')


def test_sub_table_placeholder_counts_as_declared():
    assert 'defaults_keys_are_attributes' not in rules_hit(base())


def test_empty_attribute_is_index_only():
    s = base()
    s['attributes']['idx'] = {}
    assert 'device_attrs_have_wire' not in rules_hit(s)


def test_cli_always_exits_zero(capsys):
    assert g1_rules.main([]) == 0
    assert 'G1 schema rules report' in capsys.readouterr().out

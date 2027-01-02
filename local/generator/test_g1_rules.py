"""Fixture tests for local/generator/g1_rules.py: one passing and one failing case per rule."""
import copy
import os
import sys

import pytest
import yaml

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
    s['methods']['frobnicate_demo'] = {'type': 'upsert'}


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


EXECUTE_WIRE = copy.deepcopy(WIRE)
EXECUTE_WIRE['demo']['attributes'].update({
    'demoflush': {'syntax': 'INTEGER', 'type': 'integer', 'access': 'ru',
                  'sources': {'mops': {'read': {'field': 'demoFlush'}}}},
    'demodurable': {'syntax': 'INTEGER', 'type': 'integer', 'access': 'ru',
                    'sources': {'mops': {'read': {'field': 'demoDurable'}}}},
})
EXECUTE_MIBS = (
    dict(MIBS[0],
         demoflush="SYNTAX INTEGER { other(1), flush(2) } MAX-ACCESS read-write "
                   "DESCRIPTION \"Setting the object to flush will clear statistics. "
                   "Reading the object always returns 'other'.\"",
         demodurable='SYNTAX INTEGER { active(1), inactive(2) } MAX-ACCESS read-write '
                     'DESCRIPTION "Setting the variable to active(1) enables the profile."'),
    MIBS[1],
)


def execute_base():
    s = base()
    s['attributes']['flush'] = {'wire': 'demoflush', 'source': 'demo'}
    s['attributes']['active'] = {'wire': 'demodurable', 'source': 'demo'}
    s['methods']['clear_demo'] = {'type': 'execute', 'fields': ['flush'],
                                  'index_filter': r'^\d+/\d+$'}
    return s


def execute_hits(s, wire=None):
    return {f['rule'] for f in g1_rules.check_schema(
        'demo.yaml', s, EXECUTE_WIRE if wire is None else wire, EXECUTE_MIBS)}


@breaks('execute_is_mib_action')
def _(s):
    s['methods']['clear_demo'] = {'type': 'execute', 'fields': ['mode']}


def test_execute_mib_action_passes():
    assert execute_hits(execute_base()) == set()


@pytest.mark.parametrize('change', [
    {'fields': ['active']},
    {'fields': []},
    {'fields': ['missing']},
    {'defaults': {}},
    {'sub_tables': {}},
    {'required': ['active']},
    {'attributes': {'active': {'wire': 'demodurable', 'source': 'demo'}}},
])
def test_execute_invalid_shape_or_stored_value_fails(change):
    s = execute_base()
    s['methods']['clear_demo'].update(change)
    assert 'execute_is_mib_action' in execute_hits(s)


def test_execute_read_only_wire_fails():
    w = copy.deepcopy(EXECUTE_WIRE)
    w['demo']['attributes']['demoflush']['access'] = 'r'
    assert 'execute_is_mib_action' in execute_hits(execute_base(), w)


def test_upsert_of_mib_action_fails():
    s = execute_base()
    s['methods']['set_demo'] = {'type': 'upsert', 'fields': ['flush']}
    assert 'execute_is_mib_action' in execute_hits(s)


def test_execute_without_fields_fails():
    s = execute_base()
    del s['methods']['clear_demo']['fields']
    assert 'execute_is_mib_action' in execute_hits(s)


@pytest.mark.parametrize('name,typ,valid', [
    ('clear_demo', 'execute', True),
    ('reset_demo', 'execute', True),
    ('flush_demo', 'execute', True),
    ('auto_disable_reset', 'execute', True),
    ('activate_demo', 'upsert', True),
    ('clear_demo', 'upsert', False),
    ('auto_disable_reset', 'upsert', False),
    ('activate_demo', 'execute', False),
    ('set_demo', 'execute', False),
    ('get_demo', 'execute', False),
    ('create_demo', 'execute', False),
    ('delete_demo', 'execute', False),
    ('auto_disable_timer', 'execute', False),
])
def test_execute_and_activate_verb_mapping(name, typ, valid):
    s = execute_base()
    field = 'active' if typ == 'upsert' else 'flush'
    s['methods'][name] = {'type': typ, 'fields': [field]}
    hits = execute_hits(s)
    assert ('method_verb_matches_type' not in hits) is valid
    assert 'method_type_declared' not in hits


@pytest.mark.parametrize('fname,name', [
    ('port_security.yaml', 'create_port_security'),
    ('port_security.yaml', 'delete_port_security'),
    ('profile.yaml', 'delete_profile'),
])
def test_crud_without_row_status_is_limited_to_named_bindings(fname, name):
    import validate_schemas
    with open(os.path.join(g1_rules.SCHEMAS_DIR, fname)) as fh:
        s = yaml.safe_load(fh)
    method = s['methods'][name]
    assert validate_schemas.validate_schema(fname, s, overlay_dirs={})[0] == []
    assert g1_rules.crud_without_row_status(fname, name, method, s['attributes'])

    changed = copy.deepcopy(s)
    changed['methods'][name]['fields'] = ['missing']
    errors, _ = validate_schemas.validate_schema(fname, changed, overlay_dirs={})
    assert any('row_status' in e for e in errors)
    findings = g1_rules.check_schema(fname, changed, g1_rules.load_wire(), ({}, {}))
    assert any(f['rule'] == 'crud_row_status' and f['method'] == name for f in findings)


@pytest.mark.parametrize('feature,name', [
    ('interface', 'clear_interface_statistics'),
    ('protection', 'auto_disable_reset'),
])
def test_live_execute_methods_pass_validation(feature, name):
    import validate_schemas
    fname = feature + '.yaml'
    with open(os.path.join(g1_rules.SCHEMAS_DIR, fname)) as fh:
        s = yaml.safe_load(fh)
    assert s['methods'][name]['type'] == 'execute'
    assert validate_schemas.validate_schema(fname, s, overlay_dirs={})[0] == []

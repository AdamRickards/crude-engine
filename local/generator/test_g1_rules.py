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
                  'trigger': 'flush',
                  'sources': {'mops': {'value_map': 'demoflush_mib',
                                       'read': {'field': 'demoFlush'}}}},
    'demodurable': {'syntax': 'INTEGER', 'type': 'integer', 'access': 'ru',
                    'sources': {'mops': {'read': {'field': 'demoDurable'}}}},
})
EXECUTE_WIRE['demo']['value_maps']['demoflush_mib'] = {'1': 'other', '2': 'flush'}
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
    """An execute method bound to a writable one-shot MIB action passes every G1 rule."""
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
    """An execute method with output data, missing fields or stored values is flagged by execute_is_mib_action."""
    s = execute_base()
    s['methods']['clear_demo'].update(change)
    assert 'execute_is_mib_action' in execute_hits(s)


def test_execute_read_only_wire_fails():
    """An execute method bound to read-only wire is flagged by execute_is_mib_action."""
    w = copy.deepcopy(EXECUTE_WIRE)
    w['demo']['attributes']['demoflush']['access'] = 'r'
    assert 'execute_is_mib_action' in execute_hits(execute_base(), w)


def test_upsert_of_mib_action_fails():
    """An upsert that writes a one-shot MIB action is flagged by execute_is_mib_action."""
    s = execute_base()
    s['methods']['set_demo'] = {'type': 'upsert', 'fields': ['flush']}
    assert 'execute_is_mib_action' in execute_hits(s)


def test_execute_without_fields_fails():
    """An execute method without fields is flagged by execute_is_mib_action."""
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
    """Action verbs map to execute, activate maps to upsert, and mismatched verbs are flagged."""
    s = execute_base()
    field = 'active' if typ == 'upsert' else 'flush'
    s['methods'][name] = {'type': typ, 'fields': [field]}
    found = [f for f in g1_rules.check_schema('demo.yaml', s, EXECUTE_WIRE, EXECUTE_MIBS)
             if f['rule'] == 'method_verb_matches_type']
    if valid:
        assert found == []
    else:
        verb = name.split('_')[0]
        expected = (f"verb {verb!r} is not a known method verb (type {typ})"
                    if name == 'auto_disable_timer' else f"{verb}_ method has type {typ}")
        assert [f['detail'] for f in found] == [expected]
        assert found[0]['method'] == name
    assert 'method_type_declared' not in execute_hits(s)


@pytest.mark.parametrize('fname,name', [
    ('port_security.yaml', 'create_port_security'),
    ('port_security.yaml', 'delete_port_security'),
    ('profile.yaml', 'delete_profile'),
])
def test_crud_without_row_status_is_limited_to_named_bindings(fname, name):
    """Only the named create/delete methods with their exact bindings may omit RowStatus; changed bindings are flagged."""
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
    """Both live action methods are declared execute and pass structural validation."""
    import validate_schemas
    fname = feature + '.yaml'
    with open(os.path.join(g1_rules.SCHEMAS_DIR, fname)) as fh:
        s = yaml.safe_load(fh)
    assert s['methods'][name]['type'] == 'execute'
    assert validate_schemas.validate_schema(fname, s, overlay_dirs={})[0] == []
    s['methods'][name]['type'] = 'not-a-method-type'
    errors, _ = validate_schemas.validate_schema(fname, s, overlay_dirs={})
    assert any("invalid type 'not-a-method-type'" in e for e in errors)


@breaks('execute_declares_trigger')
def _(s):
    s['methods']['clear_demo'] = {'type': 'execute', 'fields': ['mode']}


def trigger_findings(s, wire, mibs=EXECUTE_MIBS):
    return [f for f in g1_rules.check_schema('demo.yaml', s, wire, mibs)
            if f['rule'] == 'execute_declares_trigger']


def test_execute_trigger_label_passes():
    """An execute trigger that is a MIB enum label passes and resolves to that label and its value."""
    assert trigger_findings(execute_base(), EXECUTE_WIRE) == []
    assert g1_rules.trigger_enum(*EXECUTE_MIBS, 'demoFlush') == [('other', 1), ('flush', 2)]


@pytest.mark.parametrize('trigger', [2, '2', None, True, ['flush'], '', 'Flush', 'reset', 'active', 'other'])
def test_execute_trigger_invalid_label_fails(trigger):
    """A trigger that is numeric, non-textual, unknown, from another object or idle is flagged by execute_declares_trigger."""
    w = copy.deepcopy(EXECUTE_WIRE)
    w['demo']['attributes']['demoflush']['trigger'] = trigger
    found = trigger_findings(execute_base(), w)
    assert len(found) == 1
    assert found[0]['method'] == 'clear_demo' and found[0]['field'] == 'flush'
    assert f'trigger {trigger!r}' in found[0]['detail']


def assert_trigger_error(s, wire, fragment, mibs=EXECUTE_MIBS):
    found = trigger_findings(s, wire, mibs)
    assert any(f['rule'] == 'execute_declares_trigger'
               and f['method'] == 'clear_demo' and fragment in f['detail'] for f in found), found
    return found


def test_execute_trigger_missing_fails():
    """An execute method with no trigger or no trigger field is flagged by execute_declares_trigger."""
    w = copy.deepcopy(EXECUTE_WIRE)
    del w['demo']['attributes']['demoflush']['trigger']
    for mibs in (EXECUTE_MIBS, ({}, {})):
        found = trigger_findings(execute_base(), w, mibs)
        assert [f['detail'] for f in found] == ['wire demoflush declares no trigger']
    s = execute_base()
    s['methods']['clear_demo']['fields'] = []
    assert_trigger_error(s, EXECUTE_WIRE, 'execute declares no field for a trigger')


def custom_tc_fixture():
    s = execute_base()
    w = copy.deepcopy(EXECUTE_WIRE)
    wa = w['demo']['attributes']['demoflush']
    wa.update(syntax='DemoAction', trigger='run')
    w['demo']['value_maps']['demoflush_mib'] = {'1': 'idle', '2': 'run'}
    mibs = (dict(EXECUTE_MIBS[0], demoflush='SYNTAX DemoAction'),
            dict(EXECUTE_MIBS[1], DemoAction='SYNTAX INTEGER { idle(1), run(2) }'))
    return s, w, mibs


def test_execute_trigger_resolves_textual_conventions():
    """A locally defined textual-convention trigger passes through its enum label and value map."""
    s, w, mibs = custom_tc_fixture()
    assert trigger_findings(s, w, mibs) == []
    assert g1_rules.trigger_enum(*mibs, 'demoFlush') == [('idle', 1), ('run', 2)]


def test_execute_trigger_outside_textual_convention_fails():
    """A trigger outside its textual convention's enum, or absent from that convention's value_map, is flagged by execute_declares_trigger."""
    s, w, mibs = custom_tc_fixture()
    w['demo']['attributes']['demoflush']['trigger'] = 'flush'
    assert_trigger_error(s, w, "trigger 'flush' is not a MIB enum label of demoFlush", mibs)
    wa = w['demo']['attributes']['demoflush']
    wa['trigger'] = 'run'
    del w['demo']['value_maps']['demoflush_mib']['2']
    assert_trigger_error(s, w, "mops: trigger 'run' is missing from value_map", mibs)


def truth_fixture(trigger=True):
    s = execute_base()
    w = copy.deepcopy(EXECUTE_WIRE)
    wa = w['demo']['attributes']['demoflush']
    wa.update(syntax='TruthValue', type='boolean', trigger=trigger)
    del wa['sources']['mops']['value_map']
    mibs = (dict(EXECUTE_MIBS[0], demoflush='SYNTAX TruthValue MAX-ACCESS read-write '
                 'DESCRIPTION "Reading the object always returns false."'), EXECUTE_MIBS[1])
    return s, w, mibs


def test_execute_truthvalue_boolean_trigger_passes():
    """A YAML boolean true trigger on a TruthValue attribute passes without a value_map."""
    s, w, mibs = truth_fixture(yaml.safe_load('trigger: true')['trigger'])
    for source in (mibs, ({}, {})):
        found = g1_rules.check_schema('demo.yaml', s, w, source)
        assert [f for f in found if f['rule'] in (
            'execute_declares_trigger', 'value_map_not_for_booleans', 'two_value_kinds_map_to_bool')] == []
    assert g1_rules.trigger_enum(*mibs, 'demoFlush') == [('true', 1), ('false', 2)]


@pytest.mark.parametrize('trigger', ['true', 'false', 1, None])
def test_execute_truthvalue_non_boolean_trigger_fails(trigger):
    """A string, numeric or null trigger on a TruthValue attribute is flagged by execute_declares_trigger."""
    s, w, mibs = truth_fixture(trigger)
    for source in (mibs, ({}, {})):
        assert_trigger_error(s, w, f'trigger {trigger!r} must be a YAML boolean', source)


def test_execute_truthvalue_idle_or_unknown_trigger_fails():
    """A boolean TruthValue trigger that is idle or absent from its local enum is flagged by execute_declares_trigger."""
    s, w, mibs = truth_fixture(False)
    assert_trigger_error(s, w, 'trigger False is the idle readback of demoFlush', mibs)
    w['demo']['attributes']['demoflush']['trigger'] = True
    local = (mibs[0], dict(mibs[1], TruthValue='SYNTAX INTEGER { false(2) }'))
    assert_trigger_error(s, w, 'trigger True is not a MIB enum label of demoFlush', local)


@pytest.mark.parametrize('location', ['attribute', 'protocol', 'read', 'write', 'schema', 'overlay'])
def test_execute_truthvalue_value_map_fails(location):
    """A TruthValue trigger with an additional value_map is flagged by execute_declares_trigger."""
    s, w, mibs = truth_fixture()
    wa = w['demo']['attributes']['demoflush']
    w['demo']['value_maps']['truth_mib'] = {'1': 'true', '2': 'false'}
    target = {
        'attribute': wa,
        'protocol': wa['sources']['mops'],
        'read': wa['sources']['mops']['read'],
        'write': wa['sources']['mops'].setdefault('write', {}),
        'schema': s['attributes']['flush'],
    }
    if location == 'overlay':
        w['ssh/demo'] = {'attributes': {'demoflush': {
            'sources': {'ssh': {'value_map': 'truth_mib', 'read': {'field': 'demoFlush'}}}}}}
    else:
        target[location]['value_map'] = 'truth_mib'
    assert_trigger_error(s, w, 'TruthValue trigger must not declare value_map', mibs)


def test_execute_trigger_checks_method_override_and_protocol_overlay():
    """An invalid protocol-overlay trigger or a method override bound to wire without a trigger is flagged."""
    s = execute_base()
    w = copy.deepcopy(EXECUTE_WIRE)
    w['ssh/demo'] = {'attributes': {'demoflush': {'trigger': 'unknown'}}}
    assert_trigger_error(s, w, "ssh/demo: trigger 'unknown' is not a MIB enum label of demoFlush")

    w['ssh/demo'] = {'attributes': {'demoflush': {'trigger': 'true'}}}
    s, tw, mibs = truth_fixture()
    tw['ssh/demo'] = w['ssh/demo']
    assert_trigger_error(s, tw, "ssh/demo: trigger 'true' must be a YAML boolean", mibs)

    w = copy.deepcopy(EXECUTE_WIRE)
    s = execute_base()
    s['methods']['clear_demo']['attributes'] = {'flush': {'wire': 'demodurable', 'source': 'demo'}}
    assert_trigger_error(s, w, 'wire demodurable declares no trigger')


LIVE_TRIGGERS = [
    ('interface', 'clear_interface_statistics', 'hm2devmgmtactionflushportstats', 'flushPortStats', 2),
    ('protection', 'auto_disable_reset', 'hm2autodisableintfreset', True, 1),
]


def live_schema(feature):
    with open(os.path.join(g1_rules.SCHEMAS_DIR, feature + '.yaml')) as fh:
        return yaml.safe_load(fh)


@pytest.mark.parametrize('feature,method,wire_name,label,value', LIVE_TRIGGERS)
def test_live_execute_trigger_is_mib_label(feature, method, wire_name, label, value):
    """Each live execute method declares its enum label or TruthValue boolean and resolves to the MIB value."""
    wire = g1_rules.load_wire()
    wa = g1_rules.wire_attr(wire, 'devmgmt', wire_name)
    assert wa['trigger'] == label
    assert type(wa['trigger']) is type(label)
    mibs = g1_rules.load_mibs(g1_rules.find_mib_dir())
    findings = g1_rules.check_schema(feature + '.yaml', live_schema(feature), wire, mibs)
    assert not [f for f in findings if f['rule'] == 'execute_declares_trigger' and f['method'] == method]
    if mibs[0]:
        mib_label = ('true' if label else 'false') if isinstance(label, bool) else label
        assert dict(g1_rules.trigger_enum(*mibs, g1_rules.mib_field(wa)))[mib_label] == value


def test_execute_enum_trigger_value_map_passes():
    """An enum trigger with complete MIB value_maps passes, and removing its label from either protocol is flagged."""
    w = copy.deepcopy(EXECUTE_WIRE)
    wa = w['demo']['attributes']['demoflush']
    wa['sources']['snmp'] = {'value_map': 'demoflush_mib', 'read': {'oid': '1.2.3'}}
    assert execute_hits(execute_base(), w) == set()
    # The same fixture must signal an error when one protocol loses its trigger mapping.
    wa['sources']['snmp']['value_map'] = {'1': 'other'}
    assert_trigger_error(execute_base(), w, "snmp: trigger 'flush' is missing from value_map")


@pytest.mark.parametrize('change,expected', [
    ('remove_label', "mops: trigger 'flush' is missing from value_map"),
    ('remove_map', "mops: trigger 'flush' is missing from value_map (no value_map declared)"),
    ('dangling', "mops: value_map 'absent_mib' cannot be resolved"),
    ('wrong_value', "mops: value_map {'1': 'other', '3': 'flush'} does not match MIB enum"),
    ('reversed', "mops: trigger 'flush' is missing from value_map"),
    ('write_override', "mops: trigger 'flush' is missing from value_map"),
    ('overlay', "ssh: trigger 'flush' is missing from value_map"),
])
def test_execute_enum_trigger_value_map_fails(change, expected):
    """An enum trigger missing from its value_map or mapped inconsistently with the MIB is flagged by execute_declares_trigger."""
    w = copy.deepcopy(EXECUTE_WIRE)
    src = w['demo']['attributes']['demoflush']['sources']['mops']
    maps = w['demo']['value_maps']
    if change == 'remove_label':
        del maps['demoflush_mib']['2']
    elif change == 'remove_map':
        del src['value_map']
    elif change == 'dangling':
        src['value_map'] = 'absent_mib'
    elif change == 'wrong_value':
        maps['demoflush_mib'] = {'1': 'other', '3': 'flush'}
    elif change == 'reversed':
        src['value_map'] = {'other': 1, 'flush': 2}
    elif change == 'write_override':
        src['write'] = {'value_map': {'1': 'other'}}
    elif change == 'overlay':
        w['ssh/demo'] = {'attributes': {'demoflush': {'sources': {'ssh': {
            'value_map': 'ssh_map', 'read': {'field': 'demoFlush'}}}}},
            'value_maps': {'ssh_map': {'1': 'other'}}}
    assert_trigger_error(execute_base(), w, expected)


@pytest.mark.parametrize('protocol', ['snmp', 'mops'])
def test_live_execute_trigger_encoding_declarations(protocol):
    """Live SNMP and MOPS sources map the flush trigger to 2 and leave the boolean reset trigger to crude_boolean."""
    wire = g1_rules.load_wire()
    dev = wire['devmgmt']
    flush = dev['attributes']['hm2devmgmtactionflushportstats']
    spec = flush['sources'][protocol].get('value_map')
    assert spec == 'hm2devmgmtactionflushportstats_mib'
    assert dev['value_maps'][spec] == {'1': 'other', '2': 'flushPortStats'}
    reset = dev['attributes']['hm2autodisableintfreset']
    assert reset['trigger'] is True
    assert 'value_map' not in reset and 'value_map' not in reset['sources'][protocol]
    assert 'hm2autodisableintfreset_mib' not in dev['value_maps']
    for feature in ('interface', 'protection'):
        found = g1_rules.check_schema(feature + '.yaml', live_schema(feature), wire,
                                      g1_rules.load_mibs(g1_rules.find_mib_dir()))
        assert [f for f in found if f['rule'] in ('execute_declares_trigger', 'value_map_not_for_booleans')] == []


@pytest.mark.parametrize('protocol', ['snmp', 'mops'])
@pytest.mark.parametrize('method_feature,method,fault,expected', [
    ('interface', 'clear_interface_statistics', 'map', "trigger 'flushPortStats' is missing from value_map"),
    ('protection', 'auto_disable_reset', 'string', "trigger 'true' must be a YAML boolean"),
    ('protection', 'auto_disable_reset', 'bool_map', 'TruthValue trigger must not declare value_map'),
])
def test_live_execute_trigger_encoding_faults_flagged(protocol, method_feature, method, fault, expected):
    """Removing the live flush label from its map or misdeclaring the live reset trigger is flagged by execute_declares_trigger."""
    wire = g1_rules.load_wire()
    dev = wire['devmgmt']
    if fault == 'map':
        flush = dev['attributes']['hm2devmgmtactionflushportstats']
        flush['sources'][protocol]['value_map'] = {'1': 'other'}
    else:
        reset = dev['attributes']['hm2autodisableintfreset']
        if fault == 'string':
            reset['trigger'] = 'true'
        else:
            reset['sources'][protocol]['value_map'] = {'1': 'true', '2': 'false'}
    found = g1_rules.check_schema(method_feature + '.yaml', live_schema(method_feature), wire,
                                  g1_rules.load_mibs(g1_rules.find_mib_dir()))
    assert any(f['rule'] == 'execute_declares_trigger' and f['method'] == method
               and expected in f['detail'] for f in found), found


IFINDEX_RULE = 'ifindex_selector_declares_key_map'


def ifindex_fixture(kind='wire'):
    s = base()
    s['methods']['get_demo'].pop('key_map')
    w = copy.deepcopy(WIRE)
    mops = {'field': 'demoPortState'}
    if kind == 'wire':
        mops['index_field'] = 'ifIndex'
    w['demo']['attributes']['demoportstate'] = {
        'syntax': 'INTEGER', 'type': 'integer', 'access': 'ru',
        'sources': {'mops': {'read': mops}}}
    s['attributes']['port_state'] = {'wire': 'demoportstate', 'source': 'demo'}
    s['methods']['set_port_state'] = {'type': 'upsert', 'fields': ['port_state']}
    mibs = (dict(MIBS[0]), dict(MIBS[1]))
    if kind != 'wire':
        index = 'ifIndex' if kind == 'mib' else 'demoPortIndex'
        mibs[0].update({
            'demoportstate': 'SYNTAX INTEGER MAX-ACCESS read-write',
            'demoportentry': f'SYNTAX DemoPortEntry INDEX {{ {index} }}',
            'demoportindex': 'SYNTAX DemoInterface' if kind == 'derived' else
                             'SYNTAX InterfaceIndex' if kind == 'tc' else 'SYNTAX Integer32',
        })
        mibs[1]['DemoInterface'] = 'SYNTAX InterfaceIndex'
        mops['table'] = 'demoPortEntry'
    return s, w, mibs


def ifindex_findings(s, w, mibs):
    return [f for f in g1_rules.check_schema('demo.yaml', s, w, mibs)
            if f['rule'] == IFINDEX_RULE]


@breaks(IFINDEX_RULE)
def _(s):
    # The generic fixture needs a wire-visible port index, so use a shared wire attribute below.
    s['attributes']['generic_port'] = {'wire': 'genericport', 'source': 'demo'}
    s['methods']['set_generic_port'] = {'type': 'upsert', 'fields': ['generic_port']}


WIRE['demo']['attributes']['genericport'] = {
    'syntax': 'INTEGER', 'type': 'integer', 'access': 'ru',
    'sources': {'mops': {'read': {'field': 'genericPort', 'index_field': 'ifIndex'}}}}


@pytest.mark.parametrize('kind', ['wire', 'mib', 'tc', 'derived'])
def test_ifindex_selector_with_key_map_passes(kind):
    """A port selector indexed by ifIndex or an InterfaceIndex convention passes when its method declares key_map."""
    assert IFINDEX_RULE in g1_rules.RULES
    s, w, mibs = ifindex_fixture(kind)
    s['methods']['set_port_state']['key_map'] = 'ifindex'
    assert ifindex_findings(s, w, mibs) == []


@pytest.mark.parametrize('kind', ['wire', 'mib', 'tc', 'derived'])
@pytest.mark.parametrize('method_type', ['upsert', 'execute', 'dict', 'sub_table'])
def test_ifindex_selector_without_key_map_fails(kind, method_type):
    """A port selector on an ifIndex-indexed table without key_map is flagged by ifindex_selector_declares_key_map."""
    s, w, mibs = ifindex_fixture(kind)
    del s['methods']['set_port_state']
    if method_type == 'upsert':
        name = 'set_port_state'
        d = {'type': 'upsert', 'fields': ['port_state']}
    elif method_type == 'execute':
        name = 'reset_port_state'
        d = {'type': 'execute', 'fields': ['port_state']}
    elif method_type == 'dict':
        name = 'get_port_state'
        d = {'type': 'dict', 'primary_key': 'port_state', 'defaults': {'port_state': 0}}
    else:
        name = 'get_port_state'
        d = {'type': 'dict', 'defaults': {'ports': {}},
             'sub_tables': {'ports': {'primary_key': 'port_state',
                                      'field_map': {'port_state': 'port_state'}}}}
    s['methods'][name] = d
    if method_type in ('dict', 'sub_table'):
        # Readers render output from their own key_map even when a sibling maps ports.
        s['methods']['get_other_ports'] = {'type': 'dict', 'key_map': 'ifindex',
                                           'primary_key': 'port_state', 'defaults': {'port_state': 0}}
    found = ifindex_findings(s, w, mibs)
    assert [(f['rule'], f['method']) for f in found] == [(IFINDEX_RULE, name)]
    assert 'declare key_map: ifindex' in found[0]['detail']


@pytest.mark.parametrize('kind', ['vlan', 'bridge', 'scalar', 'compound_other_key'])
def test_non_port_selector_does_not_require_ifindex_key_map(kind):
    """Selectors that are not ifIndex ports need no ifindex key_map, while an otherwise identical port selector is flagged."""
    s, w, mibs = ifindex_fixture('vlan')
    wa = w['demo']['attributes']['demoportstate']
    if kind == 'bridge':
        del wa['sources']['mops']['read']['table']
        wa['sources']['mops']['read']['index_field'] = 'dot1dBasePort'
    elif kind == 'scalar':
        del wa['sources']['mops']['read']['table']
    elif kind == 'compound_other_key':
        mibs[0]['demoportentry'] = 'SYNTAX DemoPortEntry INDEX { ifIndex, demoVlanIndex }'
        wa['sources']['mops']['read']['field'] = 'demoPortState'
        w['demo']['attributes']['demovlanindex'] = {
            'sources': {'mops': {'read': {'field': 'demoVlanIndex', 'table': 'demoPortEntry'}}}}
        s['attributes']['vlan'] = {'wire': 'demovlanindex', 'source': 'demo'}
        s['methods']['set_port_state']['index_key'] = 'vlan'
    assert ifindex_findings(s, w, mibs) == []

    ps, pw, pm = ifindex_fixture('mib')
    found = ifindex_findings(ps, pw, pm)
    assert [(f['rule'], f['method']) for f in found] == [(IFINDEX_RULE, 'set_port_state')]


def test_ifindex_index_loaded_from_mib_parent(tmp_path):
    """MIB loading retains each object's parent so the rule can read the table entry's INDEX."""
    (tmp_path / 'DEMO.mib').write_text(
        'demoPortEntry OBJECT-TYPE\n SYNTAX DemoPortEntry\n INDEX { demoPortIndex }\n ::= { demoPortTable 1 }\n'
        'demoPortIndex OBJECT-TYPE\n SYNTAX InterfaceIndex\n ::= { demoPortEntry 1 }\n'
        'demoPortState OBJECT-TYPE\n SYNTAX INTEGER\n ::= { demoPortEntry 2 }\n')
    s, w, _ = ifindex_fixture('wire')
    del w['demo']['attributes']['demoportstate']['sources']['mops']['read']['index_field']
    mibs = g1_rules.load_mibs(str(tmp_path))
    found = ifindex_findings(s, w, mibs)
    assert [(f['rule'], f['method']) for f in found] == [(IFINDEX_RULE, 'set_port_state')]
    assert 'demoPortIndex' in found[0]['detail']


@pytest.fixture(scope='module')
def ifindex_live_data():
    return g1_rules.load_wire(), g1_rules.load_mibs(g1_rules.find_mib_dir())


def test_live_auto_disable_reset_declares_ifindex(ifindex_live_data):
    """auto_disable_reset declares key_map ifindex like its sibling getters and is not flagged by the port-selector rule."""
    assert IFINDEX_RULE in g1_rules.RULES
    s = live_schema('protection')
    assert s['methods']['auto_disable_reset'].get('key_map') == 'ifindex'
    assert s['methods']['auto_disable_reset']['key_map'] == s['methods']['get_auto_disable']['key_map']
    wire, mibs = ifindex_live_data
    found = g1_rules.check_schema('protection.yaml', s, wire, mibs)
    assert [f for f in found if f['rule'] == IFINDEX_RULE and f['method'] == 'auto_disable_reset'] == []


def test_live_auto_disable_reset_inherits_ifindex(ifindex_live_data):
    """Live auto_disable_reset inherits its siblings' ifindex mapping and is flagged only when every protection mapping is removed."""
    s = copy.deepcopy(live_schema('protection'))
    s['methods']['auto_disable_reset'].pop('key_map', None)
    wire, mibs = ifindex_live_data

    def found():
        return [f for f in g1_rules.check_schema('protection.yaml', s, wire, mibs)
                if f['rule'] == IFINDEX_RULE and f['method'] == 'auto_disable_reset']

    assert found() == []
    for method in s['methods'].values():
        method.pop('key_map', None)
        for sub in (method.get('sub_tables') or {}).values():
            sub.pop('key_map', None)
    remaining = found()
    assert len(remaining) == 1, remaining
    assert remaining[0]['detail'] == 'hm2autodisableintfreset is indexed by ifIndex; declare key_map: ifindex'


INHERITANCE_METHODS = {
    'upsert': 'set_port_state',
    'create': 'create_port_state',
    'delete': 'delete_port_state',
    'execute': 'reset_port_state',
}


def inheritance_fixture(method_type, source='method'):
    s, w, mibs = ifindex_fixture('wire')
    del s['methods']['set_port_state']
    # Keep only the fixture methods involved in this port write.
    s['methods'] = {}
    w['demo']['attributes']['demoportstate']['access'] = 'rucd'
    w['demo']['attributes']['demoportrowstatus'] = {
        'syntax': 'INTEGER', 'type': 'integer', 'access': 'crud',
        'sources': {'mops': {'read': {'field': 'demoPortRowStatus', 'index_field': 'ifIndex'}},
                    'snmp': {'read': {'oid': '1.3.6.1.4.1.99999.1.1', 'index_field': 'ifIndex'}}}}
    w['demo']['attributes']['demoportstate']['sources']['snmp'] = {
        'read': {'oid': '1.3.6.1.4.1.99999.1.2', 'index_field': 'ifIndex'}}
    s['attributes']['port_status'] = {'wire': 'demoportrowstatus', 'source': 'demo'}
    name = INHERITANCE_METHODS[method_type]
    getter = {'type': 'dict', 'defaults': {'port_state': 0}}
    if source == 'method':
        getter['key_map'] = 'ifindex'
    elif source == 'sub_table':
        getter['sub_tables'] = {'ports': {'key_map': 'ifindex', 'field_map': {}}}
    s['methods']['get_port_state'] = getter
    if method_type in ('create', 'delete'):
        d = {'type': method_type, 'row_status': 'port_status', 'fields': ['port_state']}
    else:
        d = {'type': method_type, 'fields': ['port_state']}
    s['methods'][name] = d
    return s, w, mibs, name


def engine_port_write(tmp_path, monkeypatch, s, w, name, warm=True, protocol='snmp',
                      is_setter=True, selector_only=False):
    if g1_rules.ROOT not in sys.path:
        sys.path.insert(0, g1_rules.ROOT)
    from crude_engine.engine.interpreter import FeatureEngine

    schemas = tmp_path / 'schemas'
    wires = tmp_path / 'wire'
    schemas.mkdir(exist_ok=True)
    wires.mkdir(exist_ok=True)
    (schemas / 'demo.yaml').write_text(yaml.safe_dump(s, sort_keys=False))
    for source, data in w.items():
        (wires / (source + '.yaml')).write_text(yaml.safe_dump(data, sort_keys=False))
    engine = FeatureEngine(wire_dir=str(wires), schemas_dir=str(schemas),
                           context={'ifindex_map': {'3': '1/1'},
                                    'bridge_port_map': {'9': '1/1'}} if warm else {})
    writes = []

    class Driver:
        def dispatch_batch(self, batch, index=None):
            writes.append(str(index))
            return True

        def create_row(self, proto, wire_name, index, *args, **kwargs):
            writes.append(str(index))
            return True

        def delete_row(self, proto, wire_name, index, *args, **kwargs):
            writes.append(str(index))
            return True

    monkeypatch.setattr(engine, '_get_driver', lambda *args, **kwargs: Driver())
    kwargs = {'index': '1/1', 'validate': False}
    if s['methods'][name]['type'] in ('upsert', 'execute') and not selector_only:
        kwargs['port_state'] = 1
    result = engine.execute(name, protocol, object(), is_setter=is_setter, **kwargs)
    assert result is True
    assert len(writes) == 1, writes
    return writes[0], engine


def assert_port_flagged(s, w, mibs, name):
    found = [f for f in ifindex_findings(s, w, mibs) if f['method'] == name]
    assert len(found) == 1, found
    assert found[0]['rule'] == IFINDEX_RULE
    assert 'declare key_map: ifindex' in found[0]['detail']


@pytest.mark.parametrize('source', ['method', 'sub_table'])
def test_ifindex_set_inherits_sibling_key_map(source, tmp_path, monkeypatch):
    """A setter converts a port name through a sibling method or sub-table key_map, and is flagged when no sibling supplies one."""
    s, w, mibs, name = inheritance_fixture('upsert', source)
    assert engine_port_write(tmp_path, monkeypatch, s, w, name)[0] == '3'
    assert ifindex_findings(s, w, mibs) == []
    s, w, mibs, name = inheritance_fixture('upsert', 'none')
    assert engine_port_write(tmp_path, monkeypatch, s, w, name)[0] == '1/1'
    assert_port_flagged(s, w, mibs, name)


@pytest.mark.parametrize('source', ['method', 'sub_table'])
def test_ifindex_execute_inherits_sibling_key_map(source, tmp_path, monkeypatch):
    """An execute write converts a port name through a sibling key_map, and is flagged when no sibling supplies one."""
    s, w, mibs, name = inheritance_fixture('execute', source)
    assert engine_port_write(tmp_path, monkeypatch, s, w, name, protocol='mops')[0] == '3'
    assert ifindex_findings(s, w, mibs) == []
    s, w, mibs, name = inheritance_fixture('execute', 'none')
    assert engine_port_write(tmp_path, monkeypatch, s, w, name, protocol='mops')[0] == '1/1'
    assert_port_flagged(s, w, mibs, name)


def check_crud_inheritance(method_type, source, tmp_path, monkeypatch):
    s, w, mibs, name = inheritance_fixture(method_type, source)
    assert engine_port_write(tmp_path, monkeypatch, s, w, name)[0] == '1/1'
    assert_port_flagged(s, w, mibs, name)

    # The method's own key_map is ignored by the CRUD pipeline as well.
    s['methods'][name]['key_map'] = 'ifindex'
    assert engine_port_write(tmp_path, monkeypatch, s, w, name)[0] == '1/1'
    assert_port_flagged(s, w, mibs, name)

    s['attributes']['port_index'] = {'wire': 'ifindex', 'source': 'demo', 'value_map': 'ifindex'}
    assert engine_port_write(tmp_path, monkeypatch, s, w, name)[0] == '3'
    assert [f for f in ifindex_findings(s, w, mibs) if f['method'] == name] == []


@pytest.mark.parametrize('source', ['method', 'sub_table'])
def test_ifindex_create_does_not_inherit_key_map(source, tmp_path, monkeypatch):
    """Create ignores sibling and own key_map and is flagged unless an attribute value_map converts its index."""
    check_crud_inheritance('create', source, tmp_path, monkeypatch)


@pytest.mark.parametrize('source', ['method', 'sub_table'])
def test_ifindex_delete_does_not_inherit_key_map(source, tmp_path, monkeypatch):
    """Delete ignores sibling and own key_map and is flagged unless the dispatch-time index attribute converts its index."""
    check_crud_inheritance('delete', source, tmp_path, monkeypatch)


def test_ifindex_inheritance_uses_first_declared_mapping(tmp_path, monkeypatch):
    """The first declared method key_map wins over a later ifindex declaration, with a later sub-table able to supply ifindex."""
    s, w, mibs, name = inheritance_fixture('upsert', 'none')
    s['methods']['get_port_state']['key_map'] = 'bridge_port'
    s['methods'][name]['key_map'] = 'ifindex'
    assert engine_port_write(tmp_path, monkeypatch, s, w, name)[0] == '9'
    assert_port_flagged(s, w, mibs, name)

    s['methods'][name]['sub_tables'] = {'ports': {'key_map': 'bridge_port', 'field_map': {}}}
    s['methods']['get_port_state']['sub_tables'] = {'ports': {'key_map': 'ifindex', 'field_map': {}}}
    assert engine_port_write(tmp_path, monkeypatch, s, w, name)[0] in ('3', '9')
    assert [f for f in ifindex_findings(s, w, mibs) if f['method'] == name] == []

    del s['methods']['get_port_state']['sub_tables']
    assert engine_port_write(tmp_path, monkeypatch, s, w, name)[0] == '9'
    assert_port_flagged(s, w, mibs, name)

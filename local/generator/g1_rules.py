"""G1 schema rules: named checks for docs/SCHEMA_MODEL.md and standing G1 rules.

Report-only. Findings are warnings; the CLI always exits 0.

    python3 local/generator/g1_rules.py              # outlier report
    python3 local/generator/g1_rules.py --json
    python3 local/generator/g1_rules.py --candidates # dominant patterns, not enforced
    python3 local/generator/g1_rules.py --rules      # list rule ids and sources
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys

import yaml

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(BASE_DIR, '..', '..'))
SCHEMAS_DIR = os.path.join(ROOT, 'crude_engine', 'schemas')
WIRE_DIR = os.path.join(ROOT, 'crude_engine', 'wire')

READ_TYPES = {'dict', 'list', 'list_append'}
WRITE_TYPES = {'upsert', 'create', 'delete'}
EXECUTE_TYPES = {'execute'}
METHOD_TYPES = READ_TYPES | WRITE_TYPES | EXECUTE_TYPES
TOP_KEYS = {'version', 'feature', 'description', 'methods', 'attributes'}
TOP_REQUIRED = ('version', 'feature', 'methods', 'attributes')
METHOD_KEYS = {
    'type', 'defaults', 'primary_key', 'key_map', 'index_fields', 'index_type',
    'sub_tables', 'row_status', 'index_key', 'required', 'fields',
    'index_filter', 'linked_tables', 'attributes', 'schema',
}
SUB_TABLE_KEYS = {'primary_key', 'field_map', 'defaults', 'key_map', 'child_key'}
LINKED_KEYS = {'row_status', 'fields'}
ATTR_KEYS = {
    'wire', 'source', 'access', 'value_map', 'compute', 'lookup',
    'membership_of', 'collect', 'regex', 'set_format', 'index_filter', 'key_map',
}
ACCESS_VALUES = {'r', 'ru', 'crud'}
COLLECT_VALUES = {'value', 'list'}
VERB_TYPES = {
    'get': READ_TYPES,
    'set': {'upsert'},
    'activate': {'upsert'},  # activate_profile sets hm2FMProfileActive
    'create': {'create'},
    'delete': {'delete'},
    'clear': EXECUTE_TYPES,
    'reset': EXECUTE_TYPES,
    'flush': EXECUTE_TYPES,
}
# Named methods whose action verb is not the first word of the name.
METHOD_VERB_TYPES = {
    'auto_disable_reset': EXECUTE_TYPES,
}

# These MIB objects create/delete entries directly; their MIB has no RowStatus
# for this operation. Only these methods, with exactly these bindings, may omit it.
CRUD_WITHOUT_ROW_STATUS = {
    ('port_security.yaml', 'create_port_security', 'create'): {
        ('platform-portsecurity', 'hm2agentportsecuritymacaddressadd'),
        ('platform-portsecurity', 'hm2agentportsecurityipaddressadd'),
    },
    ('port_security.yaml', 'delete_port_security', 'delete'): {
        ('platform-portsecurity', 'hm2agentportsecuritymacaddressremove'),
        ('platform-portsecurity', 'hm2agentportsecurityipaddressremove'),
    },
    ('profile.yaml', 'delete_profile', 'delete'): {
        ('filemgmt', 'hm2fmprofileaction'),
    },
}

# The MIB and CLI describe a one-shot reset, but the MIB does not state readback.
EXECUTE_READBACK_UNDECLARED = {
    'hm2autodisableintfreset': 'Port Auto Disable interface reset.',
}
CALLER_FLAGS = {'validate', 'trace'}
BOOL_TCS = {'HmEnabledStatus', 'TruthValue', 'EnabledStatus'}

NAPALM_KEYS = {
    'is_up', 'is_enabled', 'last_flapped',
    'remote_hostname', 'remote_port', 'remote_port_description',
    'remote_chassis_id', 'remote_system_name', 'remote_system_description',
    'remote_system_capab', 'remote_system_enable_capab',
    'active', 'static', 'moves', 'last_move',
}
NAPALM_NESTING = {'physical_channels', 'physical_values'}
NAPALM_METHODS = {
    'get_facts', 'get_interfaces', 'get_interfaces_ip', 'get_interfaces_counters',
    'get_lldp_neighbors', 'get_lldp_neighbors_detail', 'get_mac_address_table',
    'get_arp_table', 'get_ntp_servers', 'get_ntp_stats', 'get_users',
    'get_snmp_information', 'get_optics', 'get_config', 'get_environment',
    'get_vlans', 'get_route_to', 'get_ipv6_neighbors_table',
}

RULES = {
    'top_required_keys': 'SCHEMA_MODEL Top-Level Keys: version, feature, methods, attributes MUST',
    'top_known_keys': 'SCHEMA_MODEL Top-Level Keys: no other top-level keys are valid',
    'top_description_present': 'SCHEMA_MODEL Top-Level Keys: description SHOULD',
    'method_type_declared': 'SCHEMA_MODEL principle 3: type determines shape',
    'method_known_keys': 'SCHEMA_MODEL Method-Level Keys tables',
    'method_verb_matches_type': 'SCHEMA_MODEL How It Fits Together: get_=Read, set_/activate_=Update, create_/delete_=lifecycle, clear_/reset=Execute',
    'execute_is_mib_action': 'SCHEMA_MODEL Execute Methods: no defaults; fields bound to writable MIB action objects whose readback is idle/noop/other',
    'execute_declares_trigger': 'WIRE_SPEC Execute triggers: every execute field declares a wire trigger that resolves to a MIB enum label of its action object',
    'read_has_defaults': 'SCHEMA_MODEL Read Methods: defaults MUST',
    'defaults_keys_are_attributes': 'SCHEMA_MODEL principle 2: every defaults key MUST exist as an attribute (feature-level or method-scoped)',
    'dict_placeholder_declared': 'SCHEMA_MODEL Sub-tables: a dict placeholder in defaults is populated by sub_tables or a dict-valued attribute',
    'upsert_has_no_defaults': 'SCHEMA_MODEL Write methods: upsert methods do not have defaults',
    'crud_row_status': 'SCHEMA_MODEL CRUD Methods: row_status MUST (or linked_tables)',
    'crud_index_declared': 'SCHEMA_MODEL CRUD Methods: index_key MUST (index_fields / linked_tables / required accepted as today)',
    'ifindex_selector_declares_key_map': 'SCHEMA_MODEL Port selectors: a method whose selector or index is a port on an ifIndex-indexed MIB table MUST resolve through key_map: ifindex, declared or inherited as the engine does',
    'key_map_needs_primary_key': 'SCHEMA_MODEL Read Methods: primary_key COND, required for table getters',
    'primary_key_is_attribute': 'SCHEMA_MODEL principle 5: keys a method uses are declared attributes',
    'sub_table_required_keys': 'SCHEMA_MODEL Sub-Table Keys: primary_key MUST, field_map MUST',
    'sub_table_known_keys': 'SCHEMA_MODEL Sub-Table Keys',
    'sub_table_matches_defaults': 'SCHEMA_MODEL Sub-tables: sub-table name matches the placeholder in defaults',
    'sub_table_targets_exist': 'SCHEMA_MODEL principle 5: field_map declares nested structure over attributes',
    'linked_tables_shape': 'SCHEMA_MODEL Linked Tables: row_status MUST, fields MUST',
    'attribute_known_keys': 'SCHEMA_MODEL Attribute-Level Keys: no other attribute-level keys are valid',
    'wire_source_paired': 'SCHEMA_MODEL principle 4: wire + source bind to the device',
    'device_attrs_have_wire': 'SCHEMA_MODEL principle 2/4: device-touching attributes MUST have wire + source; compute-only MAY omit',
    'setter_attrs_have_wire': 'SCHEMA_MODEL Attribute Wire Binding: wire and source MUST for setter attrs',
    'transform_refs_exist': 'SCHEMA_MODEL attributes: compute/lookup/membership_of reference other attributes',
    'attr_enum_values': 'SCHEMA_MODEL: access r/ru/crud; collect value/list',
    'value_map_not_for_booleans': 'SCHEMA_MODEL value_map vs CRUDE: do not use value_map for booleans',
    'keys_from_device_not_napalm': 'SCHEMA_MODEL Rule 1 + 30 Aug 2026: keys come from the device, not NAPALM',
    'no_consumer_nesting': 'SCHEMA_MODEL Rule 2: no consumer-specific nesting (physical_channels)',
    'no_consumer_value_derivation': 'SCHEMA_MODEL Rule 3: no consumer-specific value derivation (mac active/static, vlan ports U/T/F)',
    'napalm_method_with_napalm_keys': 'SCHEMA_MODEL Rule 5: NAPALM method name AND NAPALM-shaped keys = consumer contortion',
    'enum_values_are_mib_labels': 'Standing rule: schema enum values are the MIB enum labels; a taste rename needs a named rule with a written reason',
    'two_value_kinds_map_to_bool': 'Standing rule: two-value kinds map to bool, with a named rule per TC for which label is True',
    'no_g1_intent_aliases': 'Standing rule (2 Jan 2027): no G1 user-intent aliases for now',
    'caller_flags_not_fields': 'Standing rule: validate= / trace= are caller-only flags',
}


def finding(rule, schema, method=None, field=None, detail=''):
    return {'rule': rule, 'schema': schema, 'method': method, 'field': field, 'detail': detail}


def load_yaml(path):
    try:
        with open(path) as fh:
            return yaml.safe_load(fh) or {}
    except FileNotFoundError:
        return None


def load_wire(wire_dir=WIRE_DIR):
    wire = {}
    for path in glob.glob(os.path.join(wire_dir, '*.yaml')):
        data = load_yaml(path)
        if isinstance(data, dict):
            wire[os.path.basename(path)[:-5]] = data
    for path in glob.glob(os.path.join(wire_dir, '*', '*.yaml')):
        proto = os.path.basename(os.path.dirname(path))
        data = load_yaml(path)
        if isinstance(data, dict):
            wire.setdefault(proto + '/' + os.path.basename(path)[:-5], data)
    return wire


def wire_attr(wire, source, name):
    for key in (source, 'ssh/' + str(source)):
        attrs = (wire.get(key) or {}).get('attributes') or {}
        if name in attrs and isinstance(attrs[name], dict):
            return attrs[name]
    return None


def wire_maps(wire, source):
    out = {}
    for key in (source, 'ssh/' + str(source)):
        out.update((wire.get(key) or {}).get('value_maps') or {})
    return out


# -- MIB enum labels -------------------------------------------------------

def _strip_comments(text):
    lines = []
    for line in text.splitlines():
        i = line.find('--')
        if i >= 0 and line.count('"', 0, i) % 2 == 0:
            line = line[:i]
        lines.append(line)
    return '\n'.join(lines)


def _labels(body):
    m = re.search(r'SYNTAX\s+[\w-]*\s*\{([^}]*)\}', body)
    if not m:
        return None
    labs = re.findall(r'([A-Za-z][\w-]*)\s*\(\s*(-?\d+)\s*\)', m.group(1))
    return [(n, int(v)) for n, v in labs] or None


def _syntax(body):
    m = re.search(r'SYNTAX\s+([\w-]+)', body)
    return m.group(1) if m else None


def find_mib_dir():
    env = os.environ.get('CRUDE_MIB_DIR')
    if env and os.path.isdir(env):
        return env
    local = os.path.join(ROOT, 'local', 'reference', 'MIBs')
    if os.path.isdir(local):
        return local
    try:
        common = subprocess.run(
            ['git', '-C', ROOT, 'rev-parse', '--git-common-dir'],
            capture_output=True, text=True, check=True).stdout.strip()
        main_local = os.path.join(os.path.dirname(os.path.abspath(os.path.join(ROOT, common))),
                                  'local', 'reference', 'MIBs')
        if os.path.isdir(main_local):
            return main_local
    except (subprocess.CalledProcessError, OSError):
        pass
    return None


class MibObjects(dict):
    """MIB object bodies, with the parent object of each OID."""

    def __init__(self):
        super().__init__()
        self.parents = {}


def load_mibs(mib_dir):
    objs, tcs = MibObjects(), {}
    if not mib_dir:
        return objs, tcs
    for path in glob.glob(os.path.join(mib_dir, '*.mib')):
        text = _strip_comments(open(path, errors='replace').read())
        for m in re.finditer(r'^\s*(\w+)\s+OBJECT-TYPE(.*?)::=\s*\{', text, re.S | re.M):
            name = m.group(1).lower()
            if name not in objs:
                objs[name] = m.group(2)
                parent = re.match(r'\s*(\w+)\s+\d+', text[m.end():m.end() + 200])
                if parent:
                    objs.parents[name] = parent.group(1)
        for m in re.finditer(
                r'^\s*(\w+)\s*::=\s*TEXTUAL-CONVENTION(.*?)'
                r'(?=^\s*\w+\s*(?:::)?=?\s*(?:TEXTUAL-CONVENTION|OBJECT-TYPE|MODULE-IDENTITY|'
                r'OBJECT-IDENTITY|NOTIFICATION-TYPE|OBJECT IDENTIFIER)|\Z)', text, re.S | re.M):
            tcs.setdefault(m.group(1), m.group(2))
    return objs, tcs


def mib_enum(objs, tcs, field, syntax):
    """Return (tc_or_syntax, [(label, value)]) for an enum object, else (syntax, None)."""
    body = objs.get(field.lower()) if field else None
    if body is not None:
        labs = _labels(body)
        syn = _syntax(body)
        if labs:
            return syn, labs
        if syn in tcs:
            return syn, _labels(tcs[syn])
        return syn, None
    if syntax in tcs:
        return syntax, _labels(tcs[syntax])
    return syntax, None


def mib_field(wa):
    for sd in (wa.get('sources') or {}).values():
        if isinstance(sd, dict):
            for op in ('read', 'write'):
                o = sd.get(op)
                if isinstance(o, dict) and o.get('field'):
                    return o['field']
    return None


def output_labels(wire, source, wa):
    """Labels the wire value_map emits, if any."""
    for sd in (wa.get('sources') or {}).values():
        if isinstance(sd, dict) and isinstance(sd.get('value_map'), str):
            mm = wire_maps(wire, source).get(sd['value_map'])
            if isinstance(mm, dict):
                return {str(k): str(v) for k, v in mm.items()}
    return None


# -- schema helpers --------------------------------------------------------

def resolve(name, methods, seen=None):
    d = methods.get(name)
    if not isinstance(d, dict) or not d.get('schema'):
        return d
    seen = seen or set()
    if name in seen or d['schema'] not in methods:
        return d
    seen.add(name)
    target = resolve(d['schema'], methods, seen)
    if not isinstance(target, dict):
        return d
    out = dict(target)
    out.update({k: v for k, v in d.items() if k != 'schema'})
    return out


def merged(name, attrs, method_attrs):
    base = attrs.get(name)
    over = method_attrs.get(name)
    if isinstance(base, dict) and isinstance(over, dict):
        m = dict(base)
        m.update(over)
        return m
    if isinstance(over, dict):
        return over
    return base


def crud_declares_index(d):
    if not isinstance(d, dict):
        return False
    if isinstance(d.get('index_key'), str) and d['index_key']:
        return True
    for k in ('index_fields', 'linked_tables', 'required'):
        if isinstance(d.get(k), list) and d[k]:
            return True
    return False


def setter_names(d, attrs):
    names = set()
    fields = d.get('fields')
    if isinstance(fields, list) and fields:
        names.update(fields)
    elif d.get('type') in ('upsert', 'execute'):
        names.update(attrs.keys())
    else:
        for k in ('required',):
            if isinstance(d.get(k), list):
                names.update(d[k])
        if isinstance(d.get('defaults'), dict):
            names.update(d['defaults'].keys())
        for k in ('row_status', 'index_key'):
            if isinstance(d.get(k), str):
                names.add(d[k])
        for lt in d.get('linked_tables') or []:
            if isinstance(lt, dict):
                if isinstance(lt.get('row_status'), str):
                    names.add(lt['row_status'])
                if isinstance(lt.get('fields'), list):
                    names.update(lt['fields'])
    if isinstance(d.get('attributes'), dict):
        names.update(d['attributes'].keys())
    return names


def output_fields(d):
    """(path, attr_name, default_value_or_None) for getter defaults and sub-table rows."""
    out = []
    defs = d.get('defaults') if isinstance(d.get('defaults'), dict) else {}
    for k, v in defs.items():
        out.append((k, k, v))
    for stn, st in (d.get('sub_tables') or {}).items():
        if not isinstance(st, dict):
            continue
        fm = st.get('field_map') if isinstance(st.get('field_map'), dict) else {}
        sd = st.get('defaults') if isinstance(st.get('defaults'), dict) else {}
        for k, v in sd.items():
            out.append((f'{stn}.{k}', fm.get(k, k), v))
        for k, a in fm.items():
            if k not in sd:
                out.append((f'{stn}.{k}', a, None))
    return out


def output_keys(d):
    keys = []
    defs = d.get('defaults') if isinstance(d.get('defaults'), dict) else {}
    keys += [(k, k) for k in defs]
    for stn, st in (d.get('sub_tables') or {}).items():
        if isinstance(st, dict):
            fm = st.get('field_map') if isinstance(st.get('field_map'), dict) else {}
            sd = st.get('defaults') if isinstance(st.get('defaults'), dict) else {}
            for k in list(fm) + [k for k in sd if k not in fm]:
                keys.append((f'{stn}.{k}', k))
    return keys


# -- checks ----------------------------------------------------------------

def crud_without_row_status(fname, method_name, d, attributes):
    """True only for the named create/delete methods whose MIBs define no RowStatus."""
    if not isinstance(d, dict) or 'row_status' in d or 'linked_tables' in d:
        return False
    expected = CRUD_WITHOUT_ROW_STATUS.get((os.path.basename(fname), method_name, d.get('type')))
    fields = d.get('fields')
    if not expected or not isinstance(fields, list) or not fields:
        return False
    ma = d.get('attributes') if isinstance(d.get('attributes'), dict) else {}
    actual = set()
    for field in fields:
        if not isinstance(field, str):
            return False
        ad = merged(field, attributes, ma)
        if not isinstance(ad, dict):
            return False
        actual.add((ad.get('source'), ad.get('wire')))
    return actual == expected


def mib_description(body):
    m = re.search(r'DESCRIPTION\s+"((?:[^"]|"")*)"', body or '', re.S)
    return ' '.join(m.group(1).split()) if m else ''


def mib_is_action(objs, tcs, field):
    """Detect a writable MIB object whose DESCRIPTION declares an idle/noop readback."""
    body = objs.get(field.lower()) if field else None
    if body is None:
        return False
    access = re.search(r'MAX-ACCESS\s+([\w-]+)', body)
    if not access or access.group(1) not in ('read-write', 'write-only', 'read-create'):
        return False
    desc = mib_description(body)
    declared = EXECUTE_READBACK_UNDECLARED.get(field.lower())
    if declared is not None and desc == declared:
        return True
    syn, labels = mib_enum(objs, tcs, field, None)
    if not labels:
        return False
    idle = {name for name, _ in labels
            if name.lower() in ('other', 'idle', 'noop', 'no-op', 'none', 'ready', 'false')}
    for sentence in re.split(r'(?<=[.!?])\s+', desc):
        if not re.search(r'\b(read(?:ing)?|returns?)\b', sentence, re.I):
            continue
        for label in idle:
            pattern = r"(?<![\w-])" + re.escape(label) + r"(?![\w-])"
            if re.search(r"(?:returns?|read(?:ing)?\s+(?:back\s+)?as)\s+(?:always\s+)?"
                         r"(?:a\s+value\s+of\s+)?['\"]?" + pattern, sentence, re.I):
                return len(labels) > 1
    return False


def check_execute(fname, mn, d, attrs, wire, mibs, add):
    objs, tcs = mibs
    rule = 'execute_is_mib_action'
    for key in ('defaults', 'sub_tables'):
        if key in d:
            add(rule, fname, mn, key, f'execute declares {key}')
    fields = d.get('fields')
    if not isinstance(fields, list) or not fields:
        add(rule, fname, mn, detail='execute must declare the MIB action object in fields')
        return
    ma = d.get('attributes') if isinstance(d.get('attributes'), dict) else {}
    checked = list(fields)
    selectors = set()
    for k in ('primary_key', 'index_key'):
        if isinstance(d.get(k), str):
            selectors.add(d[k])
    if isinstance(d.get('index_fields'), list):
        selectors.update(x for x in d['index_fields'] if isinstance(x, str))
    checked += [k for k in ma if k not in checked and k not in selectors]
    if isinstance(d.get('required'), list):
        checked += [k for k in d['required'] if k not in checked and k not in selectors]
    for an in checked:
        ad = merged(an, attrs, ma) if isinstance(an, str) else None
        if not isinstance(ad, dict) or not ad.get('wire') or not ad.get('source'):
            add(rule, fname, mn, str(an), 'execute field has no wire + source')
            continue
        wa = wire_attr(wire, ad['source'], ad['wire'])
        if not isinstance(wa, dict):
            add(rule, fname, mn, an, 'execute field wire not found')
            continue
        if not any(c in str(wa.get('access', '')) for c in ('u', 'c')):
            add(rule, fname, mn, an, 'execute field wire is not writable')
        if objs:
            field = mib_field(wa) or str(ad['wire'])
            if not mib_is_action(objs, tcs, field):
                add(rule, fname, mn, an,
                    f'{field} is not a writable MIB action with idle/noop readback')


# SNMPv2-TC (RFC 2579) is imported by vendor MIBs and is not part of the local MIB set.
# Used only to resolve execute triggers; a locally loaded textual convention takes precedence.
STANDARD_TRIGGER_ENUMS = {
    'TruthValue': [('true', 1), ('false', 2)],
}


def trigger_enum(objs, tcs, field):
    syn, labels = mib_enum(objs, tcs, field, None)
    if labels:
        return labels
    body = objs.get(field.lower()) if field else None
    if body is None or syn in tcs:
        return None
    if syn in STANDARD_TRIGGER_ENUMS:
        return STANDARD_TRIGGER_ENUMS[syn]
    # Other imported standard textual conventions, when pysnmp is installed.
    try:
        from pysnmp.smi import builder
    except ImportError:
        return None
    mb = builder.MibBuilder()
    for module in ('SNMPv2-TC', 'SNMP-FRAMEWORK-MIB', 'INET-ADDRESS-MIB'):
        try:
            tc, = mb.import_symbols(module, syn)
            named = tc.namedValues
            out = [(name, int(value)) for name, value in named.items()]
            if out:
                return out
        except Exception:
            continue
    return None


def check_trigger_maps(fname, mn, an, ad, wire, wa, prefix, trigger, label, labels, boolean, add):
    """Check the runtime encoding of an execute trigger on every protocol source."""
    rule = 'execute_declares_trigger'
    maps = dict(wire_maps(wire, ad['source']))
    sources = [('', proto, src) for proto, src in (wa.get('sources') or {}).items()]
    holders = [('', wa)]
    for key, data in wire.items():
        if isinstance(key, str) and '/' in key and key.split('/', 1)[1] == ad['source']:
            maps.update((data or {}).get('value_maps') or {})
            over = ((data or {}).get('attributes') or {}).get(ad['wire'])
            if isinstance(over, dict) and over is not wa:
                holders.append((f'{key}: ', over))
                for proto, src in (over.get('sources') or {}).items():
                    sources = [x for x in sources if x[1] != proto]
                    sources.append((f'{key}: ', proto, src))

    def report(where, detail):
        add(rule, fname, mn, an, f'{where}{detail}')

    if prefix:
        overlay_proto = prefix[:-2].split('/', 1)[0]
        sources = [x for x in sources if x[1] == overlay_proto]

    if boolean:
        for hprefix, holder in holders + [('schema: ', ad)]:
            if 'value_map' in holder:
                report(hprefix, 'TruthValue trigger must not declare value_map; crude_boolean encodes it')
        for mprefix, proto, src in sources:
            if not isinstance(src, dict):
                continue
            branches = [('', src)] + [(f'.{b}', src[b]) for b in ('read', 'write', 'create')
                                      if isinstance(src.get(b), dict)]
            for suffix, entry in branches:
                if 'value_map' in entry:
                    report(f'{mprefix}{proto}{suffix}: ',
                           'TruthValue trigger must not declare value_map; crude_boolean encodes it')
        return

    if not sources:
        report(prefix, f'wire declares no value_map for trigger {trigger!r}')
    for mprefix, proto, src in sources:
        where = f'{prefix or mprefix}{proto}: '
        entry = src if isinstance(src, dict) else {}
        if isinstance(entry.get('write'), dict) and 'value_map' in entry['write']:
            entry = entry['write']
        if 'value_map' not in entry:
            report(where, f'trigger {trigger!r} is missing from value_map (no value_map declared)')
            continue
        spec = entry['value_map']
        vm = spec if isinstance(spec, dict) else maps.get(spec) if isinstance(spec, str) else None
        if not isinstance(vm, dict):
            report(where, f'value_map {spec!r} cannot be resolved')
            continue
        matches = [k for k, v in vm.items() if isinstance(v, str) and v == label]
        if not matches:
            report(where, f'trigger {trigger!r} is missing from value_map')
            continue
        if labels:
            expected = {str(v): n for n, v in labels}
            if vm != expected:
                report(where, f'value_map {vm!r} does not match MIB enum {expected!r}')
        elif len(matches) != 1:
            report(where, f'value_map repeats trigger {trigger!r}')


def check_execute_trigger(fname, mn, d, attrs, wire, mibs, add):
    objs, tcs = mibs
    rule = 'execute_declares_trigger'
    fields = d.get('fields')
    if not isinstance(fields, list) or not fields:
        add(rule, fname, mn, detail='execute declares no field for a trigger')
        return
    ma = d.get('attributes') if isinstance(d.get('attributes'), dict) else {}
    for an in fields:
        ad = merged(an, attrs, ma) if isinstance(an, str) else None
        if not isinstance(ad, dict) or not ad.get('wire') or not ad.get('source'):
            add(rule, fname, mn, str(an), 'execute field has no wire + source for a trigger')
            continue
        wa = wire_attr(wire, ad['source'], ad['wire'])
        if not isinstance(wa, dict):
            add(rule, fname, mn, an, 'execute field wire not found')
            continue
        if 'trigger' not in wa:
            add(rule, fname, mn, an, f"wire {ad['wire']} declares no trigger")
            continue
        field = mib_field(wa) or str(ad['wire'])
        declarations = [('', wa['trigger'])]
        for key, data in wire.items():
            if isinstance(key, str) and '/' in key and key.split('/', 1)[1] == ad['source']:
                over = ((data or {}).get('attributes') or {}).get(ad['wire'])
                if isinstance(over, dict) and over is not wa and 'trigger' in over:
                    declarations.append((f'{key}: ', over['trigger']))
        labels = trigger_enum(objs, tcs, field) if objs else None
        syntax = (_syntax(objs.get(field.lower(), '')) if objs else None) or wa.get('syntax')
        boolean = syntax == 'TruthValue'
        for prefix, trigger in declarations:
            label = trigger
            if boolean:
                if not isinstance(trigger, bool):
                    add(rule, fname, mn, an,
                        f'{prefix}trigger {trigger!r} must be a YAML boolean (true or false) for TruthValue')
                    continue
                label = 'true' if trigger else 'false'
            if not isinstance(label, str) or not label:
                add(rule, fname, mn, an,
                    f'{prefix}trigger {trigger!r} must be a MIB enum label (string)')
            elif objs and not labels:
                add(rule, fname, mn, an, f'{prefix}{field} has no resolvable MIB enum')
            elif objs and label not in dict(labels):
                add(rule, fname, mn, an,
                    f'{prefix}trigger {trigger!r} is not a MIB enum label of {field} '
                    f'{[name for name, _ in labels]}')
            elif objs and label.lower() in ('other', 'idle', 'noop', 'no-op', 'none', 'ready', 'false'):
                # Reject the idle value only when the MIB itself identifies it as such.
                desc = mib_description(objs.get(field.lower(), ''))
                readback = re.search(
                    r"(?:returns?\s+(?:a\s+value\s+of\s+)?)['\"]?" + re.escape(label) + r"(?![\w-])",
                    desc, re.I)
                if readback:
                    add(rule, fname, mn, an, f'{prefix}trigger {trigger!r} is the idle readback of {field}')
                else:
                    check_trigger_maps(fname, mn, an, ad, wire, wa, prefix, trigger, label, labels, boolean, add)
            else:
                check_trigger_maps(fname, mn, an, ad, wire, wa, prefix, trigger, label, labels, boolean, add)


def _mib_clauses(body):
    return re.sub(r'"(?:[^"]|"")*"', '""', body or '')


def interface_index(name, objs, tcs):
    """ifIndex itself, or an index object whose syntax is an InterfaceIndex convention."""
    name = re.sub(r'^IMPLIED\s+', '', str(name).strip())
    if name.lower() == 'ifindex':
        return True
    syn = _syntax(_mib_clauses(objs.get(name.lower(), '')))
    seen = set()
    while syn and syn not in seen:
        if syn in ('InterfaceIndex', 'InterfaceIndexOrZero'):
            return True
        seen.add(syn)
        syn = _syntax(_mib_clauses(tcs.get(syn, '')))
    return False


def binding_indexes(wa, objs, tcs):
    """Return the table INDEX from the MIB, falling back to the wire declaration."""
    parents = getattr(objs, 'parents', {})
    branches = []
    sources = wa.get('sources') or {}
    if isinstance(sources, dict):
        for src in sources.values():
            if isinstance(src, dict):
                branches.append(src)
                branches.extend(src[k] for k in ('read', 'write', 'create') if isinstance(src.get(k), dict))
    tables = []
    for br in branches:
        if br.get('field'):
            parent = parents.get(str(br['field']).lower())
            if parent:
                tables.append(parent)
        if br.get('table'):
            tables.append(str(br['table']))
    for table in tables:
        seen = set()
        while table and table.lower() not in seen:
            seen.add(table.lower())
            body = _mib_clauses(objs.get(table.lower(), ''))
            m = re.search(r'\bINDEX\s*\{([^}]*)\}', body)
            if m:
                return [re.sub(r'^IMPLIED\s+', '', x.strip()) for x in m.group(1).split(',') if x.strip()]
            aug = re.search(r'\bAUGMENTS\s*\{\s*(\w+)\s*\}', body)
            table = aug.group(1) if aug else None
    found = []
    for br in branches:
        fields = br.get('index_fields')
        values = fields if isinstance(fields, list) and fields else [br.get('index_field')]
        current = []
        for v in values:
            if isinstance(v, dict):
                v = v.get('name')
            if isinstance(v, str) and v:
                current.append(v)
        if any(interface_index(v, objs, tcs) for v in current):
            return current
        if current and not found:
            found = current
    return found


def ingress_key_maps(methods, d, mn=None):
    """Return the key_maps _resolve_index applies to a write (interpreter.py 1414-1457)."""
    ms = methods if isinstance(methods, dict) else {mn: d}
    applied = []
    for m_def in ms.values():
        if isinstance(m_def, dict) and m_def.get('key_map'):
            applied.append(m_def['key_map'])
            break
    for m_def in ms.values():
        if not isinstance(m_def, dict):
            continue
        sub_tables = m_def.get('sub_tables', {})
        if not isinstance(sub_tables, dict):
            continue
        for st_def in sub_tables.values():
            if not isinstance(st_def, dict):
                continue
            km = st_def.get('key_map')
            if isinstance(km, str):
                applied.append(km)
                return applied
    return applied


def crud_attribute_maps_ifindex(d, attrs, wire):
    """Create and delete ignore key_map but may translate the index through an attribute value_map."""
    # interpreter.py 1076-1083: method-scoped attributes replace top-level ones.
    ma = d.get('attributes') if isinstance(d.get('attributes'), dict) else {}
    effective = dict(attrs)
    effective.update(ma)
    t = d.get('type')

    def is_ifindex(a):
        return isinstance(a, dict) and bool(a.get('wire')) and a.get('value_map') == 'ifindex'

    if t == 'create':
        # interpreter.py 1851-1856
        for a in effective.values():
            if isinstance(a, dict) and isinstance(a.get('value_map'), str):
                if a['value_map'] == 'ifindex':
                    return True
                break
        # interpreter.py 1974-1979
        index_key = d.get('index_key', '')
        if index_key and isinstance(index_key, str) and is_ifindex(effective.get(index_key)):
            return True
        return False

    if t == 'delete':
        # interpreter.py 2045-2055, 2102-2164
        rs_name = d.get('row_status')
        linked = d.get('linked_tables')
        if not rs_name and isinstance(linked, list) and linked and isinstance(linked[0], dict):
            rs_name = linked[0].get('row_status')
        rs = effective.get(rs_name) if isinstance(rs_name, str) else None
        if not isinstance(rs, dict) or not rs.get('wire'):
            return False
        rs_wire = rs['wire']
        rs_def = wire_attr(wire, rs.get('source'), rs_wire) or {}
        sources = rs_def.get('sources') if isinstance(rs_def.get('sources'), dict) else {}
        wd = wire.get(rs.get('source')) or wire.get('ssh/' + str(rs.get('source'))) or {}
        wire_attrs = wd.get('attributes') or {}

        def index_field(wa, protocol):
            if not isinstance(wa, dict):
                return ''
            srcs = wa.get('sources') or {}
            ps = srcs.get(protocol, {}) if isinstance(srcs, dict) else {}
            src = ps.get('read', ps) if isinstance(ps, dict) else {}
            idx = src.get('index_field', '') if isinstance(src, dict) else ''
            return idx if idx and idx != '_enumerate' else ''

        results = []
        for protocol in sources:
            idx = index_field(wire_attrs.get(rs_wire, {}), protocol)
            if not idx:
                for wa in wire_attrs.values():
                    idx = index_field(wa, protocol)
                    if idx:
                        break
            mapped = False
            for a in effective.values():
                if isinstance(a, dict) and str(a.get('wire', '')).lower() == str(idx).lower():
                    mapped = is_ifindex(a)
                    break
            results.append(mapped)
        return bool(results) and all(results)
    return False


def check_ifindex_selector(fname, mn, d, attrs, wire, mibs, add, methods=None):
    """Report port selectors whose index the engine does not translate to ifIndex.

    Report-only. Line references are to crude_engine/engine/interpreter.py.
    Dispatch: execute_resolved, lines 159-171. The write paths resolve their index without
    branching on protocol, so inheritance is the same for SNMP, MOPS and SSH.

    - set (upsert) and execute (when written, is_setter=True) use
      _pipeline_ingress, line 1495, which passes every method of the feature to
      _resolve_index. The first method in declaration order with a truthy
      key_map is used, whatever that method's type (lines 1428-1433). Then the
      first string key_map on any method's sub-table is also applied
      (lines 1447-1455). The current method's own later declaration has no
      precedence over an earlier method.
    - create uses _resolve_crud_index_create (lines 1754-1757): no key_map,
      only the first attribute-level string value_map (lines 1851-1856), and
      the index_key attribute during dispatch (lines 1974-1979).
    - delete calls _resolve_index with an empty methods mapping (lines
      1744-1748), so neither its own nor a sibling's key_map applies. Its
      dispatch may translate the matching index attribute (lines 2048-2055).
    - Readers keep their own declarations: _shape_table_output and
      _apply_sub_tables remap output keys only from the method or sub-table
      itself (lines 201, 279-293 and 448-453).

    The sibling scan sees the raw method definitions loaded at lines 1076-1083.
    Any selected mapping converts the index only when its context map is
    populated; step_value_map returns the value unchanged for an empty map
    (lines 908-927). See _resolve_context_map, lines 1358-1361.
    """
    objs, tcs = mibs
    rule = 'ifindex_selector_declares_key_map'
    ma = d.get('attributes') if isinstance(d.get('attributes'), dict) else {}
    t = d.get('type')
    subs = d.get('sub_tables') if isinstance(d.get('sub_tables'), dict) else {}
    defs = d.get('defaults') if isinstance(d.get('defaults'), dict) else {}

    def names_of(value):
        return list(value) if isinstance(value, (list, tuple, set)) else []

    applied = ingress_key_maps(methods, d, mn)
    if t in READ_TYPES:
        mapped = bool(d.get('key_map'))
    elif t in ('create', 'delete'):
        mapped = crud_attribute_maps_ifindex(d, attrs, wire)
    else:
        mapped = 'ifindex' in applied

    def check(names, selector, holder, path=None):
        if t in READ_TYPES:
            if holder.get('key_map'):
                return
        elif mapped:
            return
        for an in names:
            if not isinstance(an, str):
                continue
            ad = merged(an, attrs, ma)
            if not isinstance(ad, dict) or not ad.get('wire') or not ad.get('source'):
                continue
            wa = wire_attr(wire, ad['source'], ad['wire'])
            if not isinstance(wa, dict):
                continue
            indexes = binding_indexes(wa, objs, tcs)
            ports = [i for i in indexes if interface_index(i, objs, tcs)]
            if not ports:
                continue
            # A compound table keyed by another value (for example an ARP entry
            # keyed by IP address) does not use the port as this method's selector.
            if len(indexes) > 1 and isinstance(selector, str) and not holder.get('index_fields'):
                sel = merged(selector, attrs, ma)
                if isinstance(sel, dict) and sel.get('wire'):
                    sw = wire_attr(wire, sel.get('source'), sel['wire'])
                    if isinstance(sw, dict):
                        sf = str(mib_field(sw) or sel['wire']).lower()
                        other = [i.lower() for i in indexes if i not in ports]
                        if sf in other:
                            continue
            add(rule, fname, mn, path or (selector if isinstance(selector, str) else an),
                f'{ad["wire"]} is indexed by {", ".join(indexes)}; declare key_map: ifindex')
            return

    declared = []
    for k in ('index_fields',):
        declared.extend(names_of(d.get(k)))

    if t in READ_TYPES:
        selector = d.get('index_key') or d.get('primary_key')
        if selector or declared or d.get('index_filter'):
            names = [selector] + declared + [
                k for k, v in defs.items() if k not in subs]
            check(names, selector, d)
    else:
        selector = d.get('index_key') or d.get('primary_key')
        names = [selector] + declared
        for k in ('row_status',):
            if isinstance(d.get(k), str):
                names.append(d[k])
        for lt in names_of(d.get('linked_tables')):
            if isinstance(lt, dict):
                names.append(lt.get('row_status'))
                names.extend(names_of(lt.get('fields')))
        implicit = t == 'upsert' and not d.get('fields')
        if implicit and isinstance(d.get('index_key'), str) and ma:
            # A method-scoped setter that names its selector uses only its own attributes.
            write_names = list(ma)
        elif implicit and methods and mn.startswith('set_') and isinstance(
                methods.get('get_' + mn[4:]), dict):
            # An unrestricted setter paired with a getter writes the getter's scope.
            getter = resolve('get_' + mn[4:], methods)
            gm = getter.get('attributes') if isinstance(getter.get('attributes'), dict) else {}
            ma = dict(gm)
            for k, v in (d.get('attributes') or {}).items():
                ma[k] = merged(k, gm, {k: v})
            write_names = [a for _, a, _ in output_fields(getter)]
            write_names.extend(d.get('attributes') or {})
            # Writable attributes that no getter lists are also available to the setter.
            listed = set()
            for other_name, other in methods.items():
                if isinstance(other, dict):
                    other = resolve(other_name, methods)
                    if isinstance(other, dict) and other.get('type') in READ_TYPES:
                        listed.update(a for _, a, _ in output_fields(other) if isinstance(a, str))
                        listed.update((other.get('attributes') or {}).keys())
            write_names.extend(a for a in attrs if a not in listed and a not in ma)
        else:
            write_names = sorted(str(n) for n in setter_names(d, dict(attrs, **ma)))
        if implicit:
            filtered = []
            for n in write_names:
                ad = merged(n, attrs, ma) if isinstance(n, str) else None
                wa = wire_attr(wire, ad.get('source'), ad.get('wire')) if isinstance(ad, dict) and ad.get('wire') else None
                if isinstance(wa, dict) and wa.get('access') == 'r':
                    continue
                filtered.append(n)
            write_names = filtered
        names.extend(write_names)
        if not d.get('fields') and t in ('create', 'delete') and not any(names):
            names.extend(attrs)
        check(names, selector, d)

    for sn, st in subs.items():
        if not isinstance(st, dict):
            continue
        fm = st.get('field_map') if isinstance(st.get('field_map'), dict) else {}
        sd = st.get('defaults') if isinstance(st.get('defaults'), dict) else {}
        pk = st.get('primary_key')
        mapped_pk = fm.get(pk, pk) if isinstance(pk, str) else None
        names = [mapped_pk] + list(fm.values()) + [fm.get(k, k) for k in sd]
        check(names, mapped_pk, st, path=f'sub_tables.{sn}')


def check_schema(fname, schema, wire, mibs):
    objs, tcs = mibs
    f = []
    add = lambda *a, **k: f.append(finding(*a, **k))
    if not isinstance(schema, dict):
        add('top_required_keys', fname, detail='schema is not a mapping')
        return f

    missing = [k for k in TOP_REQUIRED if k not in schema]
    if missing:
        add('top_required_keys', fname, detail=f'missing {missing}')
    extra = sorted(set(schema) - TOP_KEYS)
    if extra:
        add('top_known_keys', fname, detail=f'unknown top-level keys {extra}')
    if 'description' not in schema:
        add('top_description_present', fname, detail='no description')

    methods = schema.get('methods') if isinstance(schema.get('methods'), dict) else {}
    attrs = schema.get('attributes') if isinstance(schema.get('attributes'), dict) else {}

    for an, ad in attrs.items():
        check_attr(fname, None, an, ad, attrs, wire, add)
    for mn, md in methods.items():
        if isinstance(md, dict) and isinstance(md.get('attributes'), dict):
            for an, ad in md['attributes'].items():
                check_attr(fname, mn, an, ad, dict(attrs, **md['attributes']), wire, add)

    for mn, raw in methods.items():
        if not isinstance(raw, dict):
            add('method_type_declared', fname, mn, detail='definition is not a mapping')
            continue
        unknown = sorted(set(raw) - METHOD_KEYS)
        if unknown:
            add('method_known_keys', fname, mn, detail=f'unknown keys {unknown}')
        d = resolve(mn, methods)
        t = d.get('type') if isinstance(d, dict) else None
        if t not in METHOD_TYPES:
            add('method_type_declared', fname, mn, detail=f'type {t!r} is not one of {sorted(METHOD_TYPES)}')
            continue
        verb = mn.split('_')[0]
        allowed_types = METHOD_VERB_TYPES.get(mn, VERB_TYPES.get(verb))
        if allowed_types is None:
            add('method_verb_matches_type', fname, mn, detail=f'verb {verb!r} is not a known method verb (type {t})')
        elif t not in allowed_types:
            add('method_verb_matches_type', fname, mn, detail=f'{verb}_ method has type {t}')

        ma = d.get('attributes') if isinstance(d.get('attributes'), dict) else {}
        known = set(attrs) | set(ma)
        subs = d.get('sub_tables') if isinstance(d.get('sub_tables'), dict) else {}

        for k in CALLER_FLAGS & (set(d.get('fields') or []) | set(d.get('defaults') or {} if isinstance(d.get('defaults'), dict) else set())):
            add('caller_flags_not_fields', fname, mn, k, 'caller-only flag declared as a method field')
        for k in CALLER_FLAGS & known:
            if k in attrs or k in ma:
                add('caller_flags_not_fields', fname, mn, k, 'caller-only flag declared as an attribute')
        for k in raw:
            if 'alias' in k:
                add('no_g1_intent_aliases', fname, mn, k, 'alias declaration on method')

        if t in READ_TYPES:
            if not isinstance(d.get('defaults'), dict):
                add('read_has_defaults', fname, mn, detail='read method has no defaults mapping')
            defs = d.get('defaults') if isinstance(d.get('defaults'), dict) else {}
            for k, v in defs.items():
                if k in known or k in subs:
                    if isinstance(v, dict) and k not in subs and not isinstance(merged(k, attrs, ma), dict):
                        add('dict_placeholder_declared', fname, mn, k, 'dict placeholder with no sub_table and no attribute')
                    continue
                add('defaults_keys_are_attributes', fname, mn, k, 'defaults key is neither an attribute nor a sub_table')
                if isinstance(v, dict):
                    add('dict_placeholder_declared', fname, mn, k, 'dict placeholder with no sub_table and no attribute')
            if d.get('key_map') and not d.get('primary_key'):
                add('key_map_needs_primary_key', fname, mn, detail=f"key_map {d['key_map']!r} without primary_key")
            pk = d.get('primary_key')
            if pk and pk not in known:
                add('primary_key_is_attribute', fname, mn, pk, 'primary_key is not an attribute')
            check_sub_tables(fname, mn, d, defs, subs, known, add)
            check_canonical(fname, mn, d, add)
            check_enums(fname, mn, d, attrs, ma, wire, mibs, add)

        check_ifindex_selector(fname, mn, d, attrs, wire, mibs, add, methods=methods)

        if t == 'upsert' and 'defaults' in d:
            add('upsert_has_no_defaults', fname, mn, detail='upsert declares defaults')

        if t == 'execute':
            check_execute(fname, mn, d, attrs, wire, mibs, add)
            check_execute_trigger(fname, mn, d, attrs, wire, mibs, add)

        # An explicit upsert of a documented one-shot action is misclassified.
        if t == 'upsert' and objs and isinstance(d.get('fields'), list):
            ma_set = d.get('attributes') if isinstance(d.get('attributes'), dict) else {}
            for an in d['fields']:
                ad = merged(an, attrs, ma_set) if isinstance(an, str) else None
                if not isinstance(ad, dict) or not ad.get('wire'):
                    continue
                wa = wire_attr(wire, ad.get('source'), ad['wire'])
                if isinstance(wa, dict):
                    field = mib_field(wa) or str(ad['wire'])
                    if mib_is_action(objs, tcs, field):
                        add('execute_is_mib_action', fname, mn, an,
                            f'upsert writes one-shot MIB action {field}; use execute')

        if t in ('create', 'delete'):
            if 'row_status' not in d and 'linked_tables' not in d and not crud_without_row_status(fname, mn, d, attrs):
                add('crud_row_status', fname, mn, detail=f'{t} has neither row_status nor linked_tables')
            rs = d.get('row_status')
            if isinstance(rs, str) and rs not in known:
                add('crud_row_status', fname, mn, rs, 'row_status is not an attribute')
            ok = crud_declares_index(d)
            pair = None
            if mn.startswith(t + '_'):
                other = ('delete_' if t == 'create' else 'create_') + mn[len(t) + 1:]
                pair = resolve(other, methods) if other in methods else None
            if not ok and not crud_declares_index(pair):
                add('crud_index_declared', fname, mn, detail=f'{t} declares no row addressing')
            for lt in d.get('linked_tables') or []:
                if not isinstance(lt, dict):
                    add('linked_tables_shape', fname, mn, detail='linked_tables item is not a mapping')
                    continue
                miss = [k for k in ('row_status', 'fields') if k not in lt]
                if t == 'delete':
                    miss = [k for k in miss if k != 'fields']
                if miss:
                    add('linked_tables_shape', fname, mn, detail=f'linked table missing {miss}')
                extra = sorted(set(lt) - LINKED_KEYS)
                if extra:
                    add('linked_tables_shape', fname, mn, detail=f'linked table unknown keys {extra}')
                if isinstance(lt.get('row_status'), str) and lt['row_status'] not in known:
                    add('linked_tables_shape', fname, mn, lt['row_status'], 'linked row_status is not an attribute')
            check_enums(fname, mn, d, attrs, ma, wire, mibs, add)

        if t in WRITE_TYPES or t in EXECUTE_TYPES:
            index_names = set()
            if isinstance(d.get('index_key'), str):
                index_names.add(d['index_key'])
            if isinstance(d.get('index_fields'), list):
                index_names.update(x for x in d['index_fields'] if isinstance(x, str))
            for an in sorted(setter_names(d, attrs)):
                if an in index_names:
                    continue
                ad = merged(an, attrs, ma)
                if not isinstance(ad, dict) or not ad:
                    continue
                if ad.get('compute') and not ad.get('wire'):
                    continue
                miss = [k for k in ('wire', 'source') if not ad.get(k)]
                if miss:
                    add('setter_attrs_have_wire', fname, mn, an, f"setter attr missing {' and '.join(miss)}")
    return f


def check_attr(fname, mn, an, ad, scope, wire, add):
    if ad is None:
        ad = {}
    if not isinstance(ad, dict):
        add('attribute_known_keys', fname, mn, an, 'attribute definition is not a mapping')
        return
    unknown = sorted(set(ad) - ATTR_KEYS)
    if unknown:
        add('attribute_known_keys', fname, mn, an, f'unknown keys {unknown}')
    if 'alias' in ' '.join(ad.keys()):
        add('no_g1_intent_aliases', fname, mn, an, 'alias declaration on attribute')
    if bool(ad.get('wire')) != bool(ad.get('source')):
        add('wire_source_paired', fname, mn, an, 'only one of wire/source declared')
    if ad and not ad.get('wire') and not any(k in ad for k in ('compute', 'lookup', 'membership_of')):
        add('device_attrs_have_wire', fname, mn, an, 'no wire and not compute/lookup/membership_of')
    comp = ad.get('compute')
    if isinstance(comp, dict):
        refs = comp.get('from') or []
        refs = refs if isinstance(refs, list) else [refs]
        for r in refs:
            if r not in scope:
                add('transform_refs_exist', fname, mn, an, f'compute.from {r!r} is not an attribute')
    look = ad.get('lookup')
    if isinstance(look, dict) and isinstance(look.get('from'), str) and look['from'] not in scope:
        add('transform_refs_exist', fname, mn, an, f"lookup.from {look['from']!r} is not an attribute")
    if isinstance(ad.get('membership_of'), str) and ad['membership_of'] not in scope:
        add('transform_refs_exist', fname, mn, an, f"membership_of {ad['membership_of']!r} is not an attribute")
    if 'access' in ad and ad['access'] not in ACCESS_VALUES:
        add('attr_enum_values', fname, mn, an, f"access {ad['access']!r} not in {sorted(ACCESS_VALUES)}")
    if 'collect' in ad and ad['collect'] not in COLLECT_VALUES | {'walk'}:
        add('attr_enum_values', fname, mn, an, f"collect {ad['collect']!r} not in ['list', 'value']")
    if 'value_map' in ad and ad.get('wire'):
        wa = wire_attr(wire, ad.get('source'), ad['wire'])
        vm = ad['value_map']
        bool_values = isinstance(vm, dict) and any(isinstance(v, bool) for v in vm.values())
        if bool_values or (isinstance(wa, dict) and wa.get('type') == 'boolean'):
            add('value_map_not_for_booleans', fname, mn, an, 'value_map on a boolean attribute')


def check_sub_tables(fname, mn, d, defs, subs, known, add):
    for stn, st in subs.items():
        if not isinstance(st, dict):
            add('sub_table_required_keys', fname, mn, stn, 'sub_table is not a mapping')
            continue
        miss = [k for k in ('primary_key', 'field_map') if k not in st]
        if miss:
            add('sub_table_required_keys', fname, mn, stn, f'sub_table missing {miss}')
        extra = sorted(set(st) - SUB_TABLE_KEYS)
        if extra:
            add('sub_table_known_keys', fname, mn, stn, f'sub_table unknown keys {extra}')
        if stn not in defs:
            add('sub_table_matches_defaults', fname, mn, stn, 'sub_table has no matching defaults placeholder')
        fm = st.get('field_map') if isinstance(st.get('field_map'), dict) else {}
        for out, ref in fm.items():
            if ref not in known:
                add('sub_table_targets_exist', fname, mn, f'{stn}.{out}', f'field_map target {ref!r} is not an attribute')
        for out in (st.get('defaults') or {}) if isinstance(st.get('defaults'), dict) else []:
            if out not in fm and out not in known:
                add('sub_table_targets_exist', fname, mn, f'{stn}.{out}', 'sub-table defaults key is neither in field_map nor an attribute')


def check_canonical(fname, mn, d, add):
    keys = output_keys(d)
    napalm = sorted({k for _, k in keys if k in NAPALM_KEYS})
    remote = sorted({k for _, k in keys if k.startswith('remote_') or k.startswith('is_')})
    hits = sorted(set(napalm) | set(remote))
    if hits:
        add('keys_from_device_not_napalm', fname, mn, ','.join(hits), 'NAPALM-shaped keys; belongs in the napalm-hios shim')
        if mn in NAPALM_METHODS:
            add('napalm_method_with_napalm_keys', fname, mn, ','.join(hits), 'NAPALM method name with NAPALM-shaped keys')
    nest = sorted({k for _, k in keys if k in NAPALM_NESTING})
    if nest:
        add('no_consumer_nesting', fname, mn, ','.join(nest), 'consumer-specific nesting')
    derived = sorted({k for _, k in keys if k in {'active', 'static', 'moves', 'last_move'}})
    if derived:
        add('no_consumer_value_derivation', fname, mn, ','.join(derived), 'consumer-derived booleans instead of the MIB value')
    ports = (d.get('defaults') or {}).get('ports') if isinstance(d.get('defaults'), dict) else None
    ports_attr = ((d.get('attributes') or {}).get('ports'))
    if ports_attr is None:
        ports_attr = None
    if fname == 'vlan.yaml' and mn == 'get_vlans' and isinstance(ports, dict):
        add('no_consumer_value_derivation', fname, mn, 'ports', 'ports dict with U/T/F is the known shim leftover; canonical is get_vlan_egress')


def check_enums(fname, mn, d, attrs, ma, wire, mibs, add):
    objs, tcs = mibs
    if not objs:
        return
    for path, an, v in output_fields(d):
        ad = merged(an, attrs, ma)
        if not isinstance(ad, dict) or not ad.get('wire'):
            continue
        wa = wire_attr(wire, ad.get('source'), ad['wire'])
        if not isinstance(wa, dict):
            continue
        syn, labs = mib_enum(objs, tcs, mib_field(wa), wa.get('syntax'))
        allowed = (wa.get('validation') or {}).get('allowed')
        source = 'MIB'
        if not labs and isinstance(allowed, list) and allowed and all(isinstance(x, str) for x in allowed):
            labs = [(x, None) for x in allowed]
            syn = syn or wa.get('syntax')
            source = 'wire validation.allowed (standard MIB not in local MIB set)'
        if not labs:
            continue
        labels = [n for n, _ in labs]
        emitted = output_labels(wire, ad.get('source'), wa)
        two = len(labels) == 2
        if isinstance(v, bool):
            if syn in BOOL_TCS or wa.get('type') == 'boolean':
                continue
            if two:
                add('two_value_kinds_map_to_bool', fname, mn, path,
                    f'bool over two-value {syn} {labels}: needs a named rule for which label is True')
            else:
                add('two_value_kinds_map_to_bool', fname, mn, path,
                    f'bool default over {len(labels)}-value {syn} {labels}')
            continue
        if isinstance(v, str) and v and v not in labels:
            via = ''
            if emitted and v in emitted.values():
                via = '; value is a wire value_map rename'
            add('enum_values_are_mib_labels', fname, mn, path,
                f'default {v!r} is not a {syn} label {labels} [{source}]{via}')


def run(schemas_dir=SCHEMAS_DIR, wire_dir=WIRE_DIR, mib_dir=None):
    wire = load_wire(wire_dir)
    mib_dir = mib_dir or find_mib_dir()
    mibs = load_mibs(mib_dir)
    findings = []
    files = sorted(f for f in os.listdir(schemas_dir) if f.endswith('.yaml'))
    schemas = {}
    for fn in files:
        schemas[fn] = load_yaml(os.path.join(schemas_dir, fn))
        findings += check_schema(fn, schemas[fn], wire, mibs)
    return findings, schemas, bool(mibs[0])


def candidates(schemas, wire, mibs):
    objs, tcs = mibs
    out = []
    snake = re.compile(r'^[a-z][a-z0-9]*(_[a-z0-9]+)*$')
    names = []
    pk_yes, pk_no = [], []
    fields_yes, fields_no = [], []
    bool_tc_bool, bool_tc_other = 0, []
    two_str, two_bool = [], []
    sub_same, sub_renamed = 0, []
    for fn, s in schemas.items():
        if not isinstance(s, dict):
            continue
        methods = s.get('methods') or {}
        attrs = s.get('attributes') or {}
        names += [(fn, 'attribute', a) for a in attrs]
        for mn, raw in methods.items():
            names.append((fn, 'method', mn))
            d = resolve(mn, methods)
            if not isinstance(d, dict):
                continue
            ma = d.get('attributes') if isinstance(d.get('attributes'), dict) else {}
            if d.get('type') == 'upsert':
                (fields_yes if d.get('fields') else fields_no).append(f'{fn}:{mn}')
            if d.get('type') not in READ_TYPES:
                continue
            defs = d.get('defaults') if isinstance(d.get('defaults'), dict) else {}
            names += [(fn, mn, k) for k in defs]
            for stn, st in (d.get('sub_tables') or {}).items():
                if not isinstance(st, dict):
                    continue
                fm = st.get('field_map') if isinstance(st.get('field_map'), dict) else {}
                names += [(fn, mn, k) for k in fm]
                for k, a in fm.items():
                    if k == a:
                        sub_same += 1
                    else:
                        sub_renamed.append(f'{fn}:{mn}.{stn}.{k}->{a}')
            pk = d.get('primary_key')
            if pk:
                (pk_yes if pk in defs else pk_no).append(f'{fn}:{mn}.{pk}')
            if not objs:
                continue
            for path, an, v in output_fields(d):
                ad = merged(an, attrs, ma)
                if not isinstance(ad, dict) or not ad.get('wire'):
                    continue
                wa = wire_attr(wire, ad.get('source'), ad['wire'])
                if not isinstance(wa, dict):
                    continue
                syn, labs = mib_enum(objs, tcs, mib_field(wa), wa.get('syntax'))
                where = f'{fn}:{mn}.{path}'
                if syn in BOOL_TCS or wa.get('syntax') in BOOL_TCS:
                    if isinstance(v, bool):
                        bool_tc_bool += 1
                    else:
                        bool_tc_other.append(f'{where}={v!r}')
                elif labs and len(labs) == 2:
                    (two_bool if isinstance(v, bool) else two_str).append(where)
    bad = [f'{a}:{b}:{c}' for a, b, c in names if not snake.match(str(c))]
    feat_bad = [fn for fn, s in schemas.items() if isinstance(s, dict) and s.get('feature') != fn[:-5]]
    out.append({'candidate': 'snake_case_names',
                'pattern': 'method, attribute and field names are lower snake_case',
                'following': len(names) - len(bad), 'total': len(names), 'outliers': bad})
    out.append({'candidate': 'feature_equals_filename',
                'pattern': 'feature equals the schema file stem',
                'following': len(schemas) - len(feat_bad), 'total': len(schemas), 'outliers': feat_bad})
    out.append({'candidate': 'boolean_tc_defaults_are_bool',
                'pattern': 'fields over HmEnabledStatus/TruthValue/EnabledStatus default to a bool',
                'following': bool_tc_bool, 'total': bool_tc_bool + len(bool_tc_other), 'outliers': bool_tc_other})
    observed = []
    observed.append({'candidate': 'sub_table_output_name_equals_attribute',
                'pattern': 'sub_tables.field_map output name equals the schema attribute name',
                'following': sub_same, 'total': sub_same + len(sub_renamed), 'outliers': sub_renamed})
    observed.append({'candidate': 'two_value_enum_kept_as_labels',
                'pattern': 'two-value enums outside the boolean TCs stay MIB labels rather than bool',
                'following': len(two_str), 'total': len(two_str) + len(two_bool),
                'outliers': [f'{x} (bool)' for x in two_bool],
                'note': 'bears on which two-value kinds the bool rule covers'})
    observed.append({'candidate': 'primary_key_repeated_in_row',
                'pattern': 'keyed getter repeats primary_key inside each row',
                'following': len(pk_yes), 'total': len(pk_yes) + len(pk_no),
                'following_examples': pk_yes, 'outliers': pk_no,
                'note': 'split, no dominant side'})
    observed.append({'candidate': 'upsert_declares_fields',
                'pattern': 'upsert declares a fields whitelist',
                'following': len(fields_yes), 'total': len(fields_yes) + len(fields_no),
                'outliers': fields_no, 'note': 'minority; SCHEMA_MODEL makes fields optional'})
    return out, observed


def report(findings, schemas, mibs_loaded, cands=None):
    by_rule = {r: [] for r in RULES}
    for x in findings:
        by_rule.setdefault(x['rule'], []).append(x)
    n_methods = sum(len(s.get('methods') or {}) for s in schemas.values() if isinstance(s, dict))
    print('G1 schema rules report (warnings only, never fails CI)')
    print(f'{len(schemas)} schemas | {n_methods} methods | {len(findings)} findings | MIB labels loaded: {mibs_loaded}')
    print()
    for rule, items in by_rule.items():
        print(f'[{rule}] {len(items)}  -- {RULES.get(rule, "")}')
        for x in items:
            where = x['schema'] + (f" {x['method']}" if x['method'] else '') + (f" {x['field']}" if x['field'] else '')
            print(f"    {where}: {x['detail']}")
    if cands is not None:
        cands, observed = cands
        print('\nCandidate rules (not enforced)')
        for c in cands:
            total = f"/{c['total']}" if 'total' in c else ''
            print(f"[{c['candidate']}] following {c['following']}{total}  -- {c['pattern']} {c.get('note', '')}")
            for o in c.get('following_examples', []):
                print(f'    following: {o}')
            for o in c['outliers']:
                print(f'    outlier: {o}')
        print('\nObserved patterns with no dominant side (not candidates)')
        for c in observed:
            print(f"[{c['candidate']}] following {c['following']}/{c['total']}  -- {c['pattern']} {c.get('note', '')}")


def main(argv=None):
    p = argparse.ArgumentParser(description='G1 schema rules (report-only)')
    p.add_argument('--json', action='store_true')
    p.add_argument('--candidates', action='store_true')
    p.add_argument('--rules', action='store_true')
    p.add_argument('--schemas-dir', default=SCHEMAS_DIR)
    p.add_argument('--mib-dir')
    a = p.parse_args(argv)
    if a.rules:
        for r, src in RULES.items():
            print(f'{r}: {src}')
        return 0
    findings, schemas, loaded = run(a.schemas_dir, mib_dir=a.mib_dir)
    cands = candidates(schemas, load_wire(), load_mibs(a.mib_dir or find_mib_dir())) if a.candidates else None
    if a.json:
        cc, obs = cands if cands is not None else (None, None)
        print(json.dumps({'findings': findings, 'candidates': cc, 'observed_no_dominant_side': obs,
                          'mib_labels_loaded': loaded}, indent=2))
    else:
        report(findings, schemas, loaded, cands)
    return 0


if __name__ == '__main__':
    sys.exit(main())

# Wire YAML Specification

> Generated from device MIBs. Never hand-edited. The raw truth layer.

## Generation & Location

Wire YAMLs are **machine-generated** from MIB XML + MOPS webUI proxy captures. They are NOT committed to git — they're regenerated per firmware version.

| Artifact | Path | Notes |
|----------|------|-------|
| Generated wire YAMLs | `local/reference/webUI/*.yaml` | 134 files, 4,058 attributes. Not in git |
| Active wire YAMLs | `crude_engine/wire/*.yaml` | Copied from reference after validation |
| Generator | `local/generator/batch_generate_webui.py` | Reads MIB XML + proxy captures |
| Overrides | `local/generator/overrides.yaml` | Manual corrections (create_method, type) |
| MIB source | `local/reference/MIBs/` | 66 firmware MIB files |
| MIB schema | `local/reference/MOPS/mops_hios.xml` | MOPS MIB tree for OID/table resolution |
| Historical attribute reference (leftover filename) | `docs/napalm-hios-2-6-schema.md` | 4,058 attribute dump (1.3M). Filename is leftover; not the live product name. Live schema contracts are `crude_engine/schemas/*.yaml`. |

## The Three-File Model

| Layer | Responsibility | Generation | Path |
|---|---|---|---|
| **Wire** | Raw OIDs, MIB fields, and Syntax | **Automated** (generator) | `crude_engine/wire/*.yaml` |
| **Schema** | Functional grouping, mapping to Wire | **Authored** (human intent) | `crude_engine/schemas/*.yaml` |
| **Adapter** | Consumer-specific shaping | **Authored** (API contract) | Per-consumer package (e.g. napalm-hios, gNMI) |

---

## 3. Wire YAML Specification (`wire/*.yaml`)

Wire files are the "Pure Truth" layer. They describe what the switch speaks on the wire.

### 3.1 Metadata
```yaml
version: 2.6.0
feature: systemInformation
```

### 3.2 Schemas (The Promise)
Defines the raw output structure of a Wire read.
```yaml
schemas:
  read_systemInformation:
    type: dict
    defaults:
      sysname: ""
      syscontact: ""
```

### 3.3 Attributes (The Source)
Each attribute maps a Wire field to its physical sources.

#### Terminology
*   **`read:`**: Replaces legacy `get:`. Defines the path for data retrieval.
*   **`write:`**: Replaces legacy `set:`. Defines the path for data mutation.

#### Access-Driven Destiny (Minimalism)
The `access:` tag dictates the requirement for a `write:` block:
*   **`access: r`**: Read-only. Only `read:` block allowed.
*   **`access: ru`**: Read-Write. The engine **implicitly** uses the `read:` path for writes. **Minimalist Rule**: Do not define a `write:` block if the path is identical to `read:`.
*   **`access: crud`**: Create-Read-Update-Delete. Implicitly maps `read:` to all mutation operations.

#### Example Attribute
```yaml
  syscontact:
    syntax: DisplayString
    type: string
    access: ru
    sources:
      snmp:
        read:
          oid: 1.3.6.1.2.1.1.4
      mops:
        read:
          mib: SNMPv2-MIB
          table: system
          field: sysContact
```

#### Execute triggers
An action attribute used by a schema method of `type: execute` MUST declare `trigger:` alongside `syntax`, `type` and `access`. The trigger must perform the action; it is never a numeric value or the idle readback value.

- **MIB enum:** `trigger:` is the exact MIB enum label, as a string. If the attribute's SYNTAX is a textual convention, the label comes from that convention's enumeration. Each protocol source references a named `value_map` that maps every MIB enum value (quoted numeric keys) to its label.
- **TruthValue:** `trigger:` is an unquoted YAML boolean. Do not add a `value_map`: `crude_boolean` already encodes TruthValue true=1 and false=2.

```yaml
value_maps:
  hm2devmgmtactionflushportstats_mib:
    '1': other
    '2': flushPortStats

attributes:
  hm2devmgmtactionflushportstats:
    syntax: INTEGER
    type: integer
    access: ru
    trigger: flushPortStats
    sources:
      snmp:
        value_map: hm2devmgmtactionflushportstats_mib
        read:
          oid: 1.3.6.1.4.1.248.11.10.1.2.5
          method: get
      mops:
        value_map: hm2devmgmtactionflushportstats_mib
        read:
          mib: HM2-DEVMGMT-MIB
          table: hm2DeviceMgmtActionGroup
          field: hm2DevMgmtActionFlushPortStats

  hm2autodisableintfreset:
    syntax: TruthValue
    type: boolean
    access: ru
    trigger: true              # TruthValue: true(1), false(2)
```

---

## 4. Schema YAML Specification (`schemas/*.yaml`)

Schema files are the "Switchboard". They map stable human names to unstable Wire names.

### 4.1 Mapping Strategy
A Schema attribute points to a Wire attribute. If the Wire attribute changes (e.g., a firmware update changes an OID), only the **Wire YAML** needs regeneration; the **Schema YAML** remains stable.

```yaml
# schemas/system.yaml
attributes:
  contact_person:
    wire: syscontact
    source: systemInformation
```

---

## 5. Data Lineage (The "How")

1.  **UI Proxy Capture**: User clicks through the Web UI. All XML traffic is saved to `/captured`.
2.  **MIB Resolution**: `batch_generate_webui.py` reads the XML, identifies attributes, and walks the MIB tree in `mops_schema.xml` to find OIDs and Tables.
3.  **Schema Enrichment**: `enrich_schema_v26.py` extracts high-fidelity syntax (e.g., `Integer32 (0..7)`) and access rules directly from the MIB XML.
4.  **Wire Generation**: The final v2.6 Wire YAML is produced, 100% compliant and ready for the `interpreter.py` engine.

---

## 6. Testing & Validation
*   **Compliance**: `cross_validate_v26.py` ensures all 134 Wire YAMLs match the Master Schema and follow the Minimalism/Terminology rules.
*   **Round-trip**: The `access: ru` flag enables automated testing of write operations by using the `read:` path as the validation baseline.

---

## 7. Release Scope and `requires:` (version gating)

> Status: proposed shape, **awaits Adam's OK**. Not applied to live `crude_engine/wire`;
> the generator writes it only into a TEMP emit (`batch_generate_MIB.py --isolated --outdir <TEMP> --catalog`).

Exclusionary by default, following Adam's existing guard precedent: assume an
attribute or method works, and tag only the exclusions.

Precedents:
* `tests/audit_safety.yaml`: `requires: minimum sw_level (L2S, L2A, L3A)` on write-audit entries.
* `tests/test_setter_pairs.py`: `SW_LEVELS = ["L2S", "L2E", "L2A", "L3S", "L3A"]` and `level_includes()`.
* napalm-hios `hios.py` device profile: `swlevel`, `swversion`, `hwtype` parsed from the device.
* `local/archive/TODO_GEMINI.md` §3.3 (`firmware_min` per family) and §3.2 (`model_regex`): the firmware floor idea is kept, but the version bounds are derived from the MIB release diff, not hand-tagged.

### 7.1 Pack scope: declared once

Platform and version are **not** repeated on every attribute. The wire tree
declares its default scope once, in `_scope.yaml` at the root of the pack:

```yaml
vendor: hirschmann
platform: hios
sw_version: {min: "07.1.10", max: "10.4.00"}   # earliest and latest loaded MIB release
catalog:
  file: local/generator/catalog/hirschmann_hios.json
  catalog_version: 1.0.0
  mibs_zip_sha256: <sha256 of MIBs.zip>
```

The vendor sits at pack level (later the `<vendor>/<version>/` pack directory), never inside a per-attribute block.

### 7.2 `requires:` on a method or attribute

Optional. **An absent `requires:` means the attribute or method applies to everything the pack was loaded for (unconditional within the pack scope). The engine treats an absent `requires:` as unconditional.**

```yaml
  hm2fanspeed:
    syntax: Unsigned32
    requires:
      sw_version: {min: "09.2.00"}          # first present in 09.2.00
      sw_version: {max: "09.4.03"}          # dropped after 09.4.03
      sw_version: {absent: ["09.4.03"]}     # missing in a release inside its range
      sw_level: L3S                          # minimum software level
      hw_type: {exclude: ["<model-regex>"]}  # hardware exclusions
```

| Key | Meaning | Source |
|---|---|---|
| `sw_version.min` | first release in which the MIB object is present, only if later than the scope min | catalog `since` |
| `sw_version.max` | last release in which the MIB object is present, only if dropped before the scope max | catalog `until` |
| `sw_version.absent` | loaded releases inside the object's range where it is missing | catalog `absent_between` |
| `sw_level` | minimum software level (L2S < L2E < L2A < L3S < L3A) | declared input only |
| `hw_type.exclude` | model regexes the attribute does not apply to | declared input only |

All keys are optional. `sw_level` and `hw_type` cannot be derived from the MIBs; they
come only from the hand-written declared input `local/generator/inputs/requires.yaml`,
where each entry carries `reason:` and `evidence:`. The shipped file is empty apart from a commented example.

Every `sw_level` / `hw_type` entry must cite vendor documentation or a MIB as its `evidence`. Values are never taken from lab devices: the repository is public and lab-derived restrictions would disclose inventory.

Out-of-scope behaviour (engine, G2): `not_supported` is a pre-flight verdict. When the catalog/`requires:` says an attribute cannot work on the connected device (sw_version, sw_level or hw_type unmet, or the version is in `absent`), the engine never sends the request to the device. A read returns the attribute as an explicit `not_supported` marker carrying the unmet requirement as its reason (never dropped silently, never guessed). A write raises a signalled error naming the requirement and the device value. `not_supported` is distinct from a device refusal, which stays `fail`. `sw_version.absent` is a membership check.

### 7.3 Catalog

`local/generator/mib_catalog.py --source MIBs.zip` rebuilds
`local/generator/catalog/hirschmann_hios.json` from the vendor bundle. For every MIB
object (name and OID) it records `since`, `until` (only if dropped before the newest
release), `absent_between`, and a `changes` history of syntax, access, enum labels,
status and OID by release. Versions come from presence across releases, because the
bundle has no AGENT-CAPABILITIES and only 1-2 REVISION clauses per module.

Release order: 07.1.10, 08.4.01, 08.6.01, 08.7.06, 08.8.00, 08.9.00, 09.0.04,
09.1.02, 09.2.00, 09.3.00, 09.4.03, 09.5.00, 09.6.01, 10.0.00, 10.1.01, 10.2.00,
10.3.04, 10.4.00. `p5` in `hios_release_p5_vNNNNN` names the HiOS MIB line, not a
version. `hios_release_v10400` (10.4.00) ships the same 65 modules as 10.3.04 and
changes no object's presence, so it is ordered as the next release on the same line.

Raw release MIBs are not committed (18 releases, about 39 MB extracted). The
catalog plus the rebuild script are committed; `--layout-dir <dir>` writes the
`hirschmann_hios/<version>/` input layout on demand, kept apart from `ietf/`.

Standard-MIB objects (IETF and IEEE) are outside the vendor bundle from which this catalog
is built. Their absence from the catalog is not a finding. They inherit the pack default
scope unless the ietf/ inputs (added in #465) are catalogued later. A Hirschmann object
absent from the catalog is reported separately as a missing-MIB finding.

validate_schemas.py reports malformed requires: blocks and a malformed _scope.yaml as
structural errors: unknown keys, malformed or reversed sw_version values, unknown sw_level
values, and invalid hw_type exclusions.

### 7.4 Engine (G2)

Reading `_scope.yaml` and `requires:` against the device's `swversion`, `swlevel` and
`hwtype` is engine work (G2, Architect). It is not implemented here.

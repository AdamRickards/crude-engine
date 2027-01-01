"""Offline proof: create payload honours wire access and never writes the row index."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from crude_engine import FeatureEngine

INDEX_COLUMNS = {
    "mops": {"hm2logsyslogserverindex", "hm2sntpclientserverindex", "hm2dnsclientserverindex", "hm2username"},
    "snmp": {
        "1.3.6.1.4.1.248.11.23.1.5.10.1.1",
        "1.3.6.1.4.1.248.11.50.1.2.3.10.1.1",
        "1.3.6.1.4.1.248.11.90.1.1.3.1.1",
        "1.3.6.1.4.1.248.11.24.1.1.1.1.1",
    },
}


def payload(engine, method, protocol, validate=True, **kwargs):
    resolved = engine.resolve_intent(method, is_setter=True, validate=validate, **kwargs)
    clean = dict(resolved.clean_kwargs)
    clean.pop("index", None)
    built = engine._build_crud_payload(
        resolved.method_def, resolved.schema_attrs, protocol, clean, resolved.validate, None)
    return {str(k).lower() for k in built["fields"]}


def main():
    engine = FeatureEngine()
    failures = []

    def check(name, ok):
        print(("PASS  " if ok else "FAIL  ") + name)
        if not ok:
            failures.append(name)

    for protocol in ("mops", "snmp"):
        idx = INDEX_COLUMNS[protocol]
        for method, named, plain in (
            ("create_syslog_server", {"server_index": 1, "ip": "192.0.2.10"}, {"index": 1, "ip": "192.0.2.10"}),
            ("create_ntp_server", {"server_index": 1, "address": "198.51.100.10"}, {"index": 1, "address": "198.51.100.10"}),
            ("create_dns_server", {"server_index": 1, "address": "192.0.2.12"}, {"index": 1, "address": "192.0.2.12"}),
        ):
            with_named = payload(engine, method, protocol, **named)
            with_index = payload(engine, method, protocol, **plain)
            check(f"{protocol} {method} server_index= omits index column", not (with_named & idx))
            check(f"{protocol} {method} index= payload unchanged by server_index=", with_named == with_index)

        user = payload(engine, "create_user", protocol, username="crudetest1", password="Xx1!aaaa")
        check(f"{protocol} create_user omits index column", not (user & idx))

        try:
            payload(engine, "create_user", protocol, username="crudetest1", password="Xx1!aaaa", default_password=False)
            raised = False
        except ValueError as exc:
            raised = "read-only" in str(exc)
        check(f"{protocol} read-only non-index field raises by default", raised)

        try:
            override = payload(engine, "create_user", protocol, validate=False,
                               username="crudetest1", password="Xx1!aaaa", default_password=False)
            allowed = len(override) > len(user)
        except ValueError:
            allowed = False
        check(f"{protocol} read-only non-index field allowed with validate=False", allowed)

    print(f"create-payload-access: {'FAIL' if failures else 'PASS'} ({len(failures)} failed)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

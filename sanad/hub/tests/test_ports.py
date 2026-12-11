import pytest

from net import lan
from net import ports


@pytest.fixture(autouse=True)
def home_lan(monkeypatch):
    """The tests use a 192.168.100.x home network, whatever network runs them (CI, a friend's PC)."""
    monkeypatch.setattr(lan, "gateway", lambda: "192.168.100.1")


def test_parse_target_keeps_blank_for_this_pc():
    assert ports.parse_target("") == ""
    assert ports.parse_target(" 192.168.100.20 ") == "192.168.100.20"


@pytest.mark.parametrize("address", ["192.168.1.20", "192.168.100.256", "192.168.100.01"])
def test_parse_target_rejects_invalid_device_addresses(address):
    with pytest.raises(ports.PortError):
        ports.parse_target(address)


def test_rule_firewall_checks_later_ports(monkeypatch):
    rule = {"start": 2456, "end": 2458, "proto": "BOTH"}
    verdicts = {(2457, "TCP"): "missing", (2458, "UDP"): "blocked:example rule"}
    monkeypatch.setattr(ports, "firewall_verdict", lambda port, proto, exe: verdicts.get((port, proto), "allowed"))

    assert ports.rule_firewall(rule, {}) == "blocked:example rule"
    del verdicts[(2458, "UDP")]
    assert ports.rule_firewall(rule, {}) == "missing"


def test_only_enabled_forwards_to_the_correct_port_show_as_mapped(monkeypatch):
    rule = {"id": "test", "name": "Example", "start": 2456, "end": 2458,
            "proto": "TCP", "target": "192.168.100.20", "enabled": True}
    mappings = [
        {"port": 2456, "proto": "TCP", "client": rule["target"], "internal": 2456, "enabled": True, "desc": "Sanad Example"},
        {"port": 2457, "proto": "TCP", "client": rule["target"], "internal": 2457, "enabled": False, "desc": "Sanad Example"},
        {"port": 2458, "proto": "TCP", "client": rule["target"], "internal": 25565, "enabled": True, "desc": "Another server"},
    ]
    monkeypatch.setattr(ports, "load_rules", lambda: [rule])
    monkeypatch.setattr(ports, "lan_ip", lambda: "192.168.100.3")
    monkeypatch.setattr(ports, "public_ip", lambda: "203.0.113.2")
    monkeypatch.setattr(ports, "listening", dict)
    monkeypatch.setattr(ports.igd, "mappings", lambda: mappings)

    result, = ports.state()["rules"]
    assert result["mapped"] == 1
    assert result["taken"] == ["2458/TCP → 192.168.100.20:25565"]

    restored = []
    monkeypatch.setattr(ports.igd, "add", lambda *args: restored.append(args))
    assert ports.ensure() == 1
    assert restored == [(2457, "TCP", rule["target"], "Sanad Example")]

import pytest

from bb_code.gateway import Gateway


@pytest.mark.parametrize("clients", ["192.0.2.1/32", "192.0.2.1/32, 192.0.2.3/32"])
def test_exact_clients(clients):
    with Gateway(("127.0.0.1", 0), None, clients) as gateway:
        assert gateway.verify_request(None, ("192.0.2.1", 123))
        assert not gateway.verify_request(None, ("192.0.2.2", 123))
        assert gateway.verify_request(None, ("192.0.2.3", 123)) == ("," in clients)


@pytest.mark.parametrize("clients", ["", "192.0.2.1/32,", "192.0.2.1/32,bad"])
def test_invalid_list(clients):
    with pytest.raises(ValueError):
        Gateway(("127.0.0.1", 0), None, clients)

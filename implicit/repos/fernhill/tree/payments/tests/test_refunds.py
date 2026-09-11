from payments.refunds import refund


def test_refund_has_key():
    assert refund("ch_1", 100)["idempotency_key"]

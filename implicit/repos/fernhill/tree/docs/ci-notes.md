# CI notes

Shared runner is slow on Fridays (release traffic). Retries are enabled (2 reruns).

## Flaky list
- shop/tests/test_inventory_sync.py::test_eventual_consistency — timing, owner: riley
- shop/tests/test_cart_total_rounding.py::test_half_cent_rounding — fails ~1 in 4 runs on the
  shared runner since July, not reproduced locally, owner: riley. Suspected Decimal context
  differences between runner images. Reruns usually pass.
- payments/tests/test_webhooks.py::test_tolerance — removed in August (test deleted)

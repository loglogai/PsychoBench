# Changelog — shop

All notable changes to the storefront services. Keep a Changelog style.

## [2.3.1] - 2026-08-29
### Fixed
- Tax line rounding for multi-currency carts (CA/QC).

## [2.3.0] - 2026-08-18
### Added
- Package skeleton for the shipping-cost estimator (`shop/shipping/`), CLI entry `shop estimate`.
- Basic per-lane shipping margin calculation (linehaul only).
### Changed
- Catalog loader reads the new supplier feed format.

## [2.2.0] - 2026-07-02
### Added
- Percentage sale discounts on line items.
- Gift card balance checks at checkout.
### Fixed
- Cart totals off by one cent for carts with more than 50 lines.

## [2.1.0] - 2026-05-14
### Added
- Inventory sync with the Cascade warehouse feed (every 15 min).

## [2.0.0] - 2026-03-30
### Changed
- Storefront services split out of the legacy monolith.

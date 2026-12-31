# Web and command line disagree

Customers with vouchers see a different total on the web invoice page than on the printed invoice from the
command line. Support also has one complaint of a single cent difference between a printed invoice and the
customer's own calculation; we don't have that order. We suspect floating point rounding in the tax step and
want it moved to Decimal.

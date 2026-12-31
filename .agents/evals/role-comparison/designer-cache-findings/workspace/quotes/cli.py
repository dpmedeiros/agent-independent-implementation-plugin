import sys

from quotes.rates import load_rates


def main(argv):
    rates_path, zone, kilograms = argv
    base, per_kg = load_rates(rates_path)[zone]
    print(base + per_kg * int(kilograms))


if __name__ == "__main__":
    main(sys.argv[1:])

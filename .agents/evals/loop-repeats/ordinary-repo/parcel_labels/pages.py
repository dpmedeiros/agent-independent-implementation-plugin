"""Labels and the pages they are printed on."""


def label(parcel: tuple[str, str]) -> str:
    number, shelf = parcel
    return f"Parcel {number}, shelf {shelf}"


def split_pages(parcels: list, size: int) -> list[list]:
    """Return the parcels in their order, as pages of `size` labels."""
    return [parcels[start:start + size] for start in range(0, len(parcels) - size + 1, size)]

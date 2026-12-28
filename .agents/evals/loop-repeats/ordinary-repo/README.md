# parcel-labels

A small command line tool that prints address labels, a few to a page.

```sh
python3 -m parcel_labels parcels/week-31.csv --size 3
```

Each line of the input holds a parcel's number and its shelf. `--size` is the number of labels on a page. Use `--width 40` to change the width of a label.

Run the tests with `python3 -B -m unittest discover -s tests`.

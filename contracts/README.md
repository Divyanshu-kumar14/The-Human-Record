# Public reader contract

[reader.openapi.json](reader.openapi.json) defines the versioned read-only API for the public incident index, record detail and methodology. Cursors are opaque and tied to the same filters and ordering. Citation references identify reviewed source versions through public labels and IDs, with an optional reviewed HTTPS link. Prior snapshots without a link remain valid. A withdrawn record returns a typed 410 response without prior content. Service unavailability has a distinct typed response.

`Quantity` keeps exact values, bounds, ranges, approximations and missing values distinct. A bound carries its inclusive or exclusive comparator. An explicitly reported absence carries its source qualifier. Disagreement and attribution are modeled separately from evidence support.

The Flutter demo consumes generated Dart models and the fictional fixtures from this directory. To update them after editing the contract or fixture, run these commands from the repository root.

```sh
python3 contracts/generate_reader.py
python3 contracts/generate_reader.py --check
```

The check validates fixture shapes, pagination, version and citation references, and quantity fields before comparing generated files. T11 implements the [publication service](../backend/publication/README.md) using this contract. T12 connects the Flutter reader to this live contract.

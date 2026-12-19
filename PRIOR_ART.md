# Prior Art and Gap Analysis: Quarry

Quarry sits next to established tools in this space. This page describes what common
alternatives cover and where Quarry adds value.

## Capability comparison

| Capability | Quarry | Typical alternative |
| --- | :---: | :---: |
| Explains every ranking decision | Yes | Score only |
| Typo tolerance with budgets | Yes | Plugin or cloud |
| Runs in one Python process offline | Yes | Elasticsearch cluster |

## The gap this project closes

Most search engines require a vendor cluster or a cloud account. Quarry is a single-process, zero-dependency search you run locally. Great for prototyping, learning how search works, or edge devices where Elasticsearch cannot run.

## What is intentionally out of scope

- No hosted service, user accounts, or cloud sync.
- No telemetry: all analysis runs locally on your machine.
- Input formats and languages are limited to those listed in the README.

## Status

This gap analysis is reviewed with each release. Comments and corrections are welcome in
[Discussions](https://github.com/nikhilgiri047/quarry/discussions).

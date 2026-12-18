Welcome to the antivenin wiki!

Antivenin checks ordinary Python functions against Markdown contracts. It uses
Z3 to prove behavior for inputs admitted by the contract and reports concrete
counterexamples when the implementation violates it.

## Quick start

Install Python 3.10 or later, [uv](https://docs.astral.sh/uv/), and a `z3`
executable on your `PATH`. Use `ANTIVENIN_Z3` or pass `--z3` to select a
specific executable.

```bash
git clone https://github.com/bradwestness/antivenin
cd antivenin
uv run antivenin verify examples
```

## Documentation

- [Spec format](Spec-Format) covers Python signatures, Markdown contracts,
  and example tables.
- [Django Polls case study](Django-Polls) shows how a verified voting policy
  works alongside a database uniqueness constraint.
- [Conformance status](https://github.com/bradwestness/antivenin/blob/main/CONFORMANCE.md)
  describes the VerifiedMark Core 0.2.0 audit and the released Python profile.

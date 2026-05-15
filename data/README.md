# `data/` — Generated at runtime

This directory is intentionally empty in the repository. All workforce data used by this framework is **synthetic and generated procedurally** by `src/data_pipeline/synthetic_data_generator.py` — there is no real personal data anywhere in this project, in any branch, in any commit history.

Generate the dataset locally with:

```bash
python -m src.data_pipeline.synthetic_data_generator --employees 8000 --output data/workforce.parquet
```

`.gitignore` is configured to exclude every `*.parquet` and `*.csv` in this directory, so a regenerated dataset cannot be accidentally committed. The only files tracked here are `.gitkeep` and this `README.md`.

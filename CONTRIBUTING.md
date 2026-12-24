# Contributing

Open an issue with a concrete failure case, integration proposal or experimental question. For detection changes, explain the score, data assumptions, baseline comparison and alert budget. Include reproducible inputs or a public source with appropriate licensing; do not include credentials, private records or personal information.

Use Python 3.11 or later and run `python -m unittest discover -s tests -v` before submitting a pull request. When changing experimental methods, also run `python -m experiments.holdout` and explain differences from the reference metrics. Changes to live source contracts should include an offline validation fixture. Keep uncertainty explicit and distinguish observed incidents from controlled injections.

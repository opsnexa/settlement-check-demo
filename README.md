# Settlement Check

Matches marketplace orders to what was actually settled and lists every rupee that does not tie up, with the reason. An Opsnexa demonstration on fictional data.

## Run it

```bash
pip install -r requirements.txt
python -m streamlit run streamlit_app.py
```

Click **Run on sample data**.

## Tests

```bash
python -m pytest
```

## What to know

- "DemoMart" is a fictional marketplace. Its fees, report layout and orders are invented, and `sample_data/answer_key.csv` lists the problems planted in the sample.
- Real marketplaces lay out their reports differently. Using this on real reports means first mapping them to the columns in `sample_data/`.
- It reports what is missing and why. It does not raise disputes or recover money.
- Regenerate the sample with `python scripts/make_sample_data.py`.

Built with the help of AI coding tools.

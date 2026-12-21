"""Real-song fixture (Daughtry - It's Not Over, YouTube UQ92eyxnxmQ): LRCLIB line starts / word counts and the
quiet gaps (≥0.3 s, < -30 dB) of the Demucs vocals stem, as observed on the user's server. The YouTube cut
has ~20 s more intro than the LRCLIB timing."""
LINES = "0.89|2.77|8;4.73|5.37|6;7.35|8.31|10;13.14|13.95|8;16.78|20.03|9;20.03|24.32|6;24.32|30.14|6;30.14|33.20|10;33.20|36.98|3;36.98|39.57|9;39.57|43.42|3;43.42|46.03|11;46.03|52.22|10;52.22|56.15|3;62.81|67.09|11;67.09|69.71|5;69.71|73.33|4;73.33|76.08|6;76.08|76.73|6;79.35|82.82|7;82.82|86.62|6;86.62|92.48|6;92.48|99.09|4;99.09|102.10|10;102.10|105.93|3;105.93|108.96|9;108.96|112.46|3;112.46|115.29|11;115.29|121.52|10;121.52|125.67|3;137.98|140.78|6;140.78|143.66|6;143.66|145.75|6;146.83|150.93|3;151.43|151.89|3;155.34|158.57|9;158.57|161.85|3;161.85|164.59|11;164.59|171.18|10;171.18|175.13|3;175.13|178.36|3;178.36|187.50|6;187.50|194.27|10;194.27|197.58|3"
GAPS = "0.0-19.1 20.8-21.1 23.1-23.5 27.5-27.8 38.7-39.1 42.4-42.8 48.2-48.6 58.3-58.6 76.0-81.6 85.6-85.9 88.3-88.6 90.0-90.3 91.7-92.1 101.2-101.6 104.9-105.3 111.1-111.9 145.6-148.1 148.2-156.1 162.4-162.7 165.7-166.0 176.8-177.1 206.4-206.9 217.9-231.6"
DURATION = 231.6


def lrclib_doc():
    from app.pipeline import align
    rows = [r.split("|") for r in LINES.split(";")]
    lines = []
    for i, (s, _e, n) in enumerate(rows):
        s = float(s)
        # LRCLIB style: a line lasts until the next one starts (capped like parse_lrc)
        nxt = float(rows[i + 1][0]) if i + 1 < len(rows) else s + 4.0
        lines.append(align.make_line(i + 1, s, min(nxt, s + 12.0), " ".join(["word"] * int(n))))
    return {"lines": lines, "offset_ms": 0, "language": "en", "source": "lrclib"}


def vocal_env(hop=0.1, seed=0):
    import numpy as np
    from app.pipeline import autoalign
    rng = np.random.default_rng(seed)
    n = int(DURATION / hop)
    db = np.full(n, -14.0) + rng.normal(0, 2.0, n)
    for g in GAPS.split():
        a, b = (float(x) for x in g.split("-"))
        db[int(a / hop):int(b / hop)] = -50.0 + rng.normal(0, 2.0, int(b / hop) - int(a / hop))
    return autoalign.env_from_db(db, hop)

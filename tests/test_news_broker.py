"""Issue c6b3ddbc3d: industry headlines matched by broker name (headlines from industry_packs.json, 28 Nov 2026)."""
from narrativ import news as N

ROWS = [{"s": "MOTILALOFS.NS", "n": "Motilal Oswal Financial Services Limited", "i": "Capital Markets"},
        {"s": "JMFINANCIL.NS", "n": "JM Financial Limited", "i": "Finance"},
        {"s": "ANGELONE.NS", "n": "Angel One Limited", "i": "Capital Markets"},
        {"s": "UTIAMC.NS", "n": "UTI Asset Management Company Limited", "i": "Capital Markets"},
        {"s": "POONAWALLA.NS", "n": "Poonawalla Fincorp Limited", "i": "Finance"},
        {"s": "MILKYMIST.NS", "n": "Milky Mist Dairy Food Limited", "i": "Food Products"},
        {"s": "MARUTI.NS", "n": "Maruti Suzuki India Limited", "i": "Automobiles"}]


def test_broker_named_as_tip_source_is_not_matched():
    f = N.matcher(ROWS)
    assert f("Defence stocks set for fresh rally? BEL, Solar Industries, HAL - Motilal Oswal names 3 shares to buy as big orders loom") == set()
    assert f("Airtel, Laurus among 6 large, mid & small-cap stock ideas by Motilal Oswal") == set()
    assert f("Poonawalla Fincorp share price: After 25% jump in 1 month, JM Financial sees 21% further upside, raises target") == {"POONAWALLA.NS"}
    assert f("Milky Mist gains 5% on JM Financial's bullish call, up 140% from IPO price") == {"MILKYMIST.NS"}
    assert f("Target price raised, according to Motilal Oswal") == set()


def test_real_broker_news_still_matched():
    f = N.matcher(ROWS)
    assert f("Motilal Oswal Q2 profit rises 20% on broking revenue") == {"MOTILALOFS.NS"}
    assert f("Angel One surges 7% on huge volume; stock nears record high in weak market") == {"ANGELONE.NS"}
    assert f("Ionic Wealth raises ₹177 crore from Angel One, Anil Kapoor and others") == {"ANGELONE.NS"}
    assert f("Market Trading Guide: Tech Mahindra, Angel One among 5 stock recommendations for Friday") == {"ANGELONE.NS"}
    assert f("JM Financial sees strong deal pipeline") == {"JMFINANCIL.NS"}  # the company's own view, not a tip
    assert f("Maruti Suzuki sees 5% rise in demand") == {"MARUTI.NS"}  # not a broker: never dropped

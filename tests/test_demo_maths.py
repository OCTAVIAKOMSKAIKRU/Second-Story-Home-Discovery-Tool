"""The demo computes in the browser; its maths must match logic/affordability.py exactly."""
import json
import os
import shutil
import subprocess

import pytest

from logic import assumptions as A
from logic.affordability import Buyer, assess, max_price

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSUME = dict(duty=A.TRANSFER_DUTY_BRACKETS, maxShare=A.MAX_SHARE, comfortable=A.COMFORTABLE_SHARE,
              minPrice=A.MIN_VALID_PRICE, maxPrice=A.MAX_VALID_PRICE)
CASES = [(inc, dep, ext, rate, term, price)
         for inc in (12_000, 22_000, 45_000) for dep in (0, 40_000) for ext in (0, 1_500)
         for rate, term in ((10.75, 20), (11.5, 30)) for price in (380_000, 699_999, 1_900_000, None)]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_js_maths_matches_python():
    js = ("const M=require(process.argv[1]);const A=JSON.parse(process.argv[2]);const C=JSON.parse(process.argv[3]);"
          "console.log(JSON.stringify(C.map(([i,d,e,r,t,p])=>{const b={income:i,deposit:d,extras:e,rate:r,term:t};"
          "return {max:M.maxPrice(b,A),a:M.assess(p,b,A)}})))")
    out = subprocess.run(["node", "-e", js, os.path.join(ROOT, "demo", "maths.js"), json.dumps(ASSUME), json.dumps(CASES)],
                         capture_output=True, text=True, check=True).stdout
    for (inc, dep, ext, rate, term, price), got in zip(CASES, json.loads(out)):
        b = Buyer(gross_income=inc, deposit=dep, monthly_extras=ext, rate_pct=rate, term_years=term)
        assert got["max"] == pytest.approx(max_price(b), abs=0.01)
        py = assess(price, b)
        assert got["a"]["verdict"] == py["verdict"]
        if py["price_known"]:
            for js_key, py_key in (("monthlyTotal", "monthly_total"), ("transferDuty", "transfer_duty"),
                                   ("upfrontCash", "upfront_cash"), ("depositGap", "deposit_gap"), ("incomeNeeded", "income_needed")):
                assert got["a"][js_key] == pytest.approx(py[py_key], abs=0.01), (js_key, inc, dep, ext, rate, term, price)

"""Quick parser checks: python tests/test_parsers.py"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import psx_fetch as pf
import make_demo as md

assert pf.num("(0.15)") == -0.15 and pf.num("1,234.5") == 1234.5 and pf.num("—") is None
mw = pf.parse_market_watch(md.mw_html())
assert "HBL" in mw and mw["HBL"]["p"] > 0 and "KSE100" in mw["HBL"]["idx"]
c = pf.parse_company(md.company_html("FFC"), "FFC")
assert c["quote"]["pe"] and c["fin_annual"] and c["fin_quarterly"] and c["ratios"]
assert c["payouts"] and c["payouts"][0]["kinds"] == ["D"] and c["payouts"][0]["bc_from"]
assert c["profile"]["fy_end"] == "December" and c["equity"]["face"] == 10
p = pf.make_payout("Nov 10, 2026", "", "Cash Dividend @ Rs. 17.50/share (D)", "15/11/2026 - 20/11/2026")
assert p["rs"] == 17.5 and p["bc_from"] == "2026-11-15"
print("all parser checks passed")

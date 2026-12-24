import datetime as dt, json, os, pathlib, sys, tempfile, unittest
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import update as u


def line(code, q, p, after, own="D", nature="", date="2026-12-15"):
    return f"""<nonDerivativeTransaction><securityTitle><value>Common Stock</value></securityTitle><transactionDate><value>{date}</value></transactionDate>
<transactionCoding><transactionFormType>4</transactionFormType><transactionCode>{code}</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>{q}</value></transactionShares><transactionPricePerShare><value>{p}</value></transactionPricePerShare></transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>{after}</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
<ownershipNature><directOrIndirectOwnership><value>{own}</value></directOrIndirectOwnership><natureOfOwnership><value>{nature}</value></natureOfOwnership></ownershipNature></nonDerivativeTransaction>"""


def form4(lines, title="President and CFO", plan="0", sym="CLF", name="GONCALVES CELSO L JR", officer="1", director="0"):
    return f"""<SEC-HEADER><ACCEPTANCE-DATETIME>20261216163005</SEC-HEADER><XML><?xml version="1.0"?>
<ownershipDocument><issuer><issuerCik>0000764065</issuerCik><issuerName>CLEVELAND-CLIFFS INC.</issuerName><issuerTradingSymbol>{sym}</issuerTradingSymbol></issuer>
<reportingOwner><reportingOwnerId><rptOwnerName>{name}</rptOwnerName></reportingOwnerId><reportingOwnerRelationship><isDirector>{director}</isDirector><isOfficer>{officer}</isOfficer><officerTitle>{title}</officerTitle></reportingOwnerRelationship></reportingOwner>
<aff10b5One>{plan}</aff10b5One><nonDerivativeTable>{lines}</nonDerivativeTable></ownershipDocument></XML>"""


HEAD = """<SEC-HEADER><ACCEPTANCE-DATETIME>20261222080112
ITEM INFORMATION:\t\tDeparture of Directors or Certain Officers; Election of Directors
ITEM INFORMATION:\t\tFinancial Statements and Exhibits
\tCOMPANY CONFORMED NAME:\t\t\tMATADOR RESOURCES CO
\tCENTRAL INDEX KEY:\t\t\t0001520006
</SEC-HEADER>body"""


class T(unittest.TestCase):
    def test_buy(self):
        r, = u.read_form4(form4(line("P", 50000, 10.22, 334542)), "a")
        self.assertEqual((r["s"], r["w"], r["b"], r["q"], r["h"], r["c"], r["f"]), ("CLF", "Celso L Goncalves Jr", 1, 50000, 334542, 1, "2026-12-16T16:30"))

    def test_accounts_add_up(self):
        r, = u.read_form4(form4(line("S", 100, 200, 900) + line("S", 50, 200, 850) + line("S", 10, 200, 40, "I", "By Trust")), "a")
        self.assertEqual((r["b"], r["q"], r["h"]), (0, 160, 890))

    def test_option_sale_and_plan(self):
        r, = u.read_form4(form4(line("M", 500, 5, 1500) + line("S", 500, 90, 1000), plan="1"), "a")
        self.assertEqual((r["x"], r["a"], r["h"]), (1, 1, 1000))

    def test_skips(self):
        self.assertEqual(u.read_form4(form4(line("A", 500, 0, 1500)), "a"), [])
        self.assertEqual(u.read_form4(form4(line("S", 10, 5, 100)), "a"), [])
        self.assertEqual(u.read_form4(form4(line("P", 10, 5, 100), sym="NONE"), "a"), [])
        self.assertEqual(u.read_form4("<ownershipDocument><bad></ownershipDocument>", "a"), [])

    def test_company_names(self):
        self.assertEqual(u.tidy("DELTA AIR LINES, INC."), "Delta Air Lines")
        self.assertEqual(u.tidy("GE Vernova Inc."), "GE Vernova")

    def test_names(self):
        for a, b in (("FORAN JOSEPH WM", "Joseph Wm Foran"), ("BERKSHIRE HATHAWAY INC", "Berkshire Hathaway Inc"), ("Cook Timothy D", "Timothy D Cook")):
            self.assertEqual(u.nice_name(a), b)

    def test_stake_names_and_prices(self):
        self.assertEqual(u.nice_name("Laurence W. Lytton", flip=False), "Laurence W. Lytton")
        self.assertEqual(u.nice_name("QM312 Limited"), "Qm312 Limited")
        self.assertFalse(u.good_price({"s": "SBLK", "p": 56340}))
        self.assertTrue(u.good_price({"s": "NVR", "p": 7400}))

    def test_headlines_match_the_company(self):
        self.assertTrue(u.about("Delta Air Lines raises outlook", "Delta Air Lines"))
        self.assertFalse(u.about("Strong storm nears Eastern Connecticut", "Eastern"))
        self.assertFalse(u.about("How many people Tesla employs in Texas", "Eastern"))
        self.assertTrue(u.about("Atlassian shares fall after earnings", "Atlassian"))

    def test_company_size(self):
        row = lambda s, p, h, k="t": {"s": s, "p": p, "h": h, "q": 10, "f": "2026-12-20"}
        feed = {"trades": [row("BIG", 20, 100), row("TINY", 2, 100), row("BRK.B", 500, 1), row("NEWCO", 10, 11_000_000), row("MYST", 10, 5)],
                "ann": [{"s": "FLOAT"}, {"s": "SMALL"}], "stakes": [{"s": "TINY"}], "news": [{"s": "TINY"}, {"s": "BIG"}]}
        ciks = {"BIG": 1, "TINY": 2, "BRK-B": 3, "FLOAT": 4, "SMALL": 5}
        u.big_enough(feed, u.sizes(feed, ciks, {1: 5e6, 2: 5e6}, {3: 2e9}, {2: 9e9, 4: 1.2e8, 5: 9e7}))
        self.assertEqual({r["s"] for r in feed["trades"]}, {"BIG", "BRK.B", "NEWCO"})
        self.assertEqual([[r["s"] for r in feed[k]] for k in ("ann", "stakes", "news")], [["FLOAT"], [], ["BIG"]])
        self.assertEqual(feed["caps"]["BIG"], 100_000_000)

    def test_8k(self):
        r, = u.read_8k(HEAD, "0001-26-1", {1520006: "MTDR"})
        self.assertEqual((r["s"], r["k"]), ("MTDR", ["5.02"]))
        self.assertEqual(u.read_8k(HEAD, "a", {}), [])

    def test_stake(self):
        t = "<ACCEPTANCE-DATETIME>20261222072600<issuerCIK>0001128928</issuerCIK><issuerName>FLOWERS FOODS INC</issuerName><reportingPersonName>Hestia Capital Management, LLC</reportingPersonName><percentOfClass>7.2</percentOfClass>"
        r, = u.read_stake(t, "a", "SCHEDULE 13D", {1128928: "FLO"})
        self.assertEqual((r["s"], r["pct"], r["new"], r["d"]), ("FLO", 7.2, 1, 1))

    def test_lists(self):
        i = "1|X|4|20261222|edgar/data/1/0000000001-26-000001.txt\n1|X|10-K|20261222|edgar/data/1/0000000001-26-000002.txt"
        self.assertEqual([a for a, _, _ in u.from_index(i)], ["0000000001-26-000001"])
        a = '<entry><link href="https://www.sec.gov/Archives/edgar/data/9/000000000126000003/0000000001-26-000003-index.htm"/><category label="form type" term="4"/></entry>'
        self.assertEqual([x[0] for x in u.from_atom(a)], ["0000000001-26-000003"])

    def test_full_run_carries_on(self):
        acc, d = "0000000001-26-000003", u.today()
        form = form4(line("P", 50000, 10.22, 334542, date=str(d))).replace("20261216", f"{d:%Y%m%d}")
        atom = f'<entry><link href="https://www.sec.gov/Archives/edgar/data/9/1/{acc}-index.htm"/><category term="4"/></entry>'

        class Fake:
            failed, saved, reads = 0, {}, 0
            def __init__(self, c): pass
            def get(self, url, limit=None, tries=4):
                if "x.test" in url: return Fake.saved.get(url.split("/")[-1].split("?")[0])
                if "company_tickers" in url: return '{"0":{"cik_str":764065,"ticker":"CLF"}}'
                if "getcurrent" in url: return atom if "type=4&" in url and "start=0&" in url else ""
                if url.endswith(acc + ".txt"): Fake.reads += 1; return form
        old, here = u.Web, os.getcwd()
        with tempfile.TemporaryDirectory() as t:
            try:
                u.Web = Fake; os.chdir(t); os.environ.update(SEC_CONTACT="Test a@b.co", SITE_URL="https://x.test", NEWS="off")
                for _ in range(2):
                    u.main()
                    Fake.saved = {f.name: f.read_text() for f in pathlib.Path("site/data").iterdir()}
            finally:
                u.Web = old; os.chdir(here)
        self.assertEqual((len(json.loads(Fake.saved["feed.json"])["trades"]), Fake.reads), (1, 1))


if __name__ == "__main__":
    unittest.main()

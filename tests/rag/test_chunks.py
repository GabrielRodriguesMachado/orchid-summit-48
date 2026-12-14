from uuid import NAMESPACE_URL, uuid5

from app.rag.index import _chunks, _lines, _rows


def test_req_s03_01_group_headers_and_visual_rows_stay_with_values():
    assert _lines("""
    <table><tr><th colspan="2">Rates</th></tr><tr><th>Debit</th><th>Credit</th></tr>
    <tr><td>1%</td><td>2%</td></tr></table>
    <div class="table-item-ca"><span>A</span><br><span>B <i>C</i></span></div>
    <div class="pricing-table-ca"><p><span>D</span><span>E</span></p></div>
    <div class="product-card"><div class="product-info"><span>F</span><span>G</span></div></div>
    <table><tr><td>Left</td><td>Right</td></tr></table>
    """) == [
        (0, "Rates Debit: 1% | Rates Credit: 2%"),
        (0, "A | B C"),
        (0, "D | E"),
        (0, "F | G"),
        (0, "Left"),
        (0, "Right"),
    ]


def test_req_s03_01_tax_subheader_and_mismatched_rows():
    assert _lines("""
    <table></table><table><tr><th>Rate</th><th>Price:</th></tr>
    <tr><td class="o-table-tax-calc__subheader">Tax:</td><td></td></tr>
    <tr><td>Short</td></tr><tr><td>3%</td><td>10</td></tr></table>
    """) == [(0, "Short"), (0, "Rate Tax: 3% | Price: 10")]


def test_req_s03_01_prices_keep_the_declared_currency_only():
    assert _lines("""
    <table><tr><th>A</th><th>B</th><th>C</th></tr>
    <tr><td>USD 4</td><td>EUR 5</td><td>6</td></tr></table><p>Price: 7</p>
    """) == [(0, "A: USD 4 | B: EUR 5 | C: 6"), (0, "Price: 7")]


def test_req_s03_01_blocks_become_lines():
    assert _lines("<div><p>Pay <b>with</b>\n  Pix</p><!-- note --><script>x()</script></div><span>loose</span>") == [
        (0, "Pay with Pix")
    ]
    assert _lines("<div>A<style>B</style><p>C</p><noscript>D</noscript>E</div>") == [(0, "A"), (0, "C"), (0, "E")]


def test_req_s03_02_line_levels():
    long = "a" * 81
    assert _lines(f"""
    <h2>A</h2><h3><span>B</span><div>C</div></h3><p><strong>Taxas</strong></p>
    <p class="Titulo">Prazos</p><p><strong>Atenção:</strong></p><p><b>{long}</b></p>
    """) == [(2, "A"), (3, "B"), (3, "C"), (7, "Taxas"), (7, "Prazos"), (0, "Atenção:"), (0, long)]


def pages():
    return [{"title": "T", "url": f"https://example.org/{i}", "collected_at": f"2026-01-{i + 1:02}"} for i in range(10)]


def documents():
    return [f"<p>{str(i) * 199}</p>".encode() for i in range(10)]


def test_req_s03_03_short_page_is_skipped():
    docs = documents()
    docs[0] += b"<p>shared</p>"
    docs[1] += b"<p>shared</p>"
    docs.append(b"<p>" + b"a" * 198 + b"</p>")
    entries = pages() + [{"title": "T", "url": "https://example.org/10", "collected_at": "2026-01-11"}]
    rows, skipped, repeated = _rows(entries, docs)
    assert (len(rows), skipped, repeated) == (10, 1, 1)
    assert rows[0][3] == "T\n" + "0" * 199


def test_req_s03_04_repeated_lines_are_removed():
    docs = documents()
    docs[0] += b"<h2>shared</h2><p>once</p>"
    docs[1] += b"<p>shared</p>" + b"<p>local</p>" * 3
    docs[2] = b"<h2>Heading</h2><p>" + b"x" * 198 + b"</p><p>common</p>"
    docs[3] += b"<p>common</p>"
    rows, skipped, repeated = _rows(pages(), docs)
    assert (len(rows), skipped, repeated) == (9, 1, 2)
    assert rows[0][3] == "T\n" + "0" * 199 + "\nonce"
    assert rows[1][3] == "T\n" + "1" * 199 + "\nlocal" * 3
    assert rows[2][3] == "T\n" + "3" * 199


def test_req_s03_05_heading_path_prefix():
    body = (0, "x" * 700)
    chunks = _chunks("T", [(2, "A"), body, (3, "B"), body, (2, "C"), body, (2, "T"), body])
    assert [c.splitlines()[0] for c in chunks] == ["T > A", "T > A > B", "T > C", "T"]


def test_req_s03_06_long_line_is_cut_at_a_space():
    line = "word " * 599 + "words"
    chunks = _chunks("T", [(0, line)])
    assert " ".join(c.removeprefix("T\n") for c in chunks) == line
    assert chunks[0] == "T\n" + "word " * 238 + "word"
    assert max(map(len, chunks)) <= 1200
    assert _chunks("T", [(0, "a" * 1300)]) == ["T\n" + "a" * 1198, "T\n" + "a" * 102]
    assert len(_chunks("T", [(0, "a" * 598), (0, "b" * 600)])) == 2
    assert _chunks("T", [(0, "a" * 597), (0, "b" * 600)]) == ["T\n" + "a" * 597 + "\n" + "b" * 600]
    chunks = _chunks("T", [(2, "A" * 500), (0, line)])
    assert all(len(c.splitlines()[0]) == 400 and len(c) <= 1200 for c in chunks)


def test_req_s03_07_small_chunks_are_joined():
    assert _chunks("T", [(2, "A"), (0, "zzz"), (2, "B"), (0, "www")]) == ["T > A\nzzz\nB\nwww"]
    assert len(_chunks("T", [(2, "A"), (0, "z" * 700), (2, "B"), (0, "w" * 700)])) == 2


def test_req_s03_08_chunk_ids_and_rows():
    docs = documents()
    docs[0] = b"<p>" + b"x" * 1300 + b"</p>"
    rows, _, _ = _rows(pages(), docs)
    assert [r[0] for r in rows[:2]] == [uuid5(NAMESPACE_URL, f"https://example.org/0#{i}") for i in range(2)]
    assert rows[0][0] == _rows(pages(), documents())[0][0][0]
    assert [r[4] for r in rows] == ["2026-01-01", *[p["collected_at"] for p in pages()]]


def test_req_s03_08_row_language_follows_the_url():
    entries = pages()
    entries[0]["url"] = "https://www.getnet.net/en/our-solutions"
    entries[1]["url"] = "https://www.getnet.net/en"
    entries[2]["url"] = "https://site.getnet.com.br/ensino/en/"
    rows, _, _ = _rows(entries, documents())
    assert [r[5] for r in rows] == ["english"] * 2 + ["portuguese"] * 8

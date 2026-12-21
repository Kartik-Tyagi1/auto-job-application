from jobapp.sources import Company, html_to_text, parse_ashby, parse_greenhouse, parse_lever

CO = Company(name="Acme", ats="greenhouse", slug="acme", category="security")


def test_html_to_text_handles_greenhouse_double_escaping():
    raw = "&lt;p&gt;Build &amp;amp; ship&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Go&lt;/li&gt;&lt;li&gt;AWS&lt;/li&gt;&lt;/ul&gt;"
    text = html_to_text(raw)
    assert "Build & ship" in text
    assert "- Go" in text and "- AWS" in text


def test_parse_greenhouse():
    payload = {"jobs": [{
        "id": 42, "title": " Security Engineer ", "absolute_url": "https://x/42",
        "location": {"name": "New York, NY"}, "content": "&lt;p&gt;Hi&lt;/p&gt;", "updated_at": "2026-12-01",
    }]}
    [job] = parse_greenhouse(CO, payload)
    assert job["source_key"] == "greenhouse:acme:42"
    assert job["title"] == "Security Engineer"
    assert job["location"] == "New York, NY"
    assert job["description"] == "Hi"
    assert job["remote"] is False


def test_parse_lever_combines_sections_and_workplace():
    payload = [{
        "id": "abc", "text": "Backend Engineer", "hostedUrl": "https://h", "applyUrl": "https://a",
        "categories": {"location": "Remote - US", "allLocations": ["Remote - US"]}, "workplaceType": "remote",
        "descriptionPlain": "About us", "lists": [{"text": "Requirements", "content": "<li>Python</li>"}],
        "additionalPlain": "Benefits", "createdAt": 1766000000000,
    }]
    [job] = parse_lever(CO, payload)
    assert job["remote"] is True
    assert job["apply_url"] == "https://a"
    assert "Requirements" in job["description"] and "- Python" in job["description"]
    assert job["posted_at"].startswith("2025-12")


def test_parse_ashby_does_not_trust_isremote_on_hybrid_roles():
    payload = {"jobs": [
        {"id": "1", "title": "SWE", "location": "Bellevue, WA", "workplaceType": "Hybrid", "isRemote": True,
         "jobUrl": "https://j/1", "descriptionPlain": "x"},
        {"id": "2", "title": "SWE", "location": "United States", "workplaceType": "Remote", "jobUrl": "https://j/2"},
        {"id": "3", "title": "Hidden", "isListed": False},
    ]}
    jobs = parse_ashby(CO, payload)
    assert [j["remote"] for j in jobs] == [False, True]

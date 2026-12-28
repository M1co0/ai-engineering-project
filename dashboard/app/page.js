import { freshnessHours, loadDigest } from "../lib/digest";

const KIND_LABEL = {
  price_up: "Price up",
  price_down: "Price down",
  spike: "Spike alert",
};

function sourcePages(claim) {
  const byPage = new Map();
  for (const row of claim.evidence) {
    const entry = byPage.get(row.source_page);
    if (entry === undefined) {
      byPage.set(row.source_page, {
        page: row.source_page,
        count: 1,
        first: row.doc_date,
        last: row.doc_date,
      });
    } else {
      entry.count += 1;
      if (row.doc_date < entry.first) entry.first = row.doc_date;
      if (row.doc_date > entry.last) entry.last = row.doc_date;
    }
  }
  return [...byPage.values()].sort((a, b) => a.page - b.page);
}

function Claims({ claims, field }) {
  if (claims.length === 0) {
    return <p className="note">No claim for this week.</p>;
  }
  return (
    <ul className="claims">
      {claims.map((claim) => (
        <li key={claim.claim_id}>
          <span className="tag">[{claim.claim_id}]</span>
          <span>{claim[field]}</span>
        </li>
      ))}
    </ul>
  );
}

export default function Page() {
  const digest = loadDigest();
  const total = digest.claims.length;
  const withSource = digest.claims.filter((claim) => claim.evidence.length > 0).length;
  const share = total === 0 ? "100.00" : ((withSource / total) * 100).toFixed(2);
  const fresh = freshnessHours(digest);

  return (
    <main>
      <header>
        <h1>Palengke</h1>
        <p>
          Weekly food price digest from Department of Agriculture (DA) daily prices,
          {" "}
          {digest.week_start} to {digest.week_end}.
        </p>
      </header>

      <div className="banner">
        Not an official service of DA, DTI or PSA. Prices are market observations
        and can be delayed, incomplete or wrong. Check the source PDF before a
        purchase, business or policy decision.
      </div>

      <section className="stats" aria-label="Digest summary">
        <div className="stat">
          <div className="label">Week</div>
          <div className="value">{digest.week_start.slice(5)} to {digest.week_end.slice(5)}</div>
        </div>
        <div className="stat">
          <div className="label">DA editions</div>
          <div className="value">{digest.documents_in_week}</div>
        </div>
        <div className="stat">
          <div className="label">Claims</div>
          <div className="value">{total}</div>
        </div>
        <div className="stat">
          <div className="label">Claims with source</div>
          <div className="value">{withSource} of {total}</div>
        </div>
        <div className="stat">
          <div className="label">Grounded</div>
          <div className="value">{share}%</div>
        </div>
        <div className="stat">
          <div className="label">Freshness</div>
          <div className="value">{fresh} h</div>
        </div>
      </section>

      <section className="card">
        <h2>This week in English</h2>
        <p className="note">
          Each sentence is one claim. The tag is its claim id in the sources table below.
        </p>
        <Claims claims={digest.claims} field="text_en" />
      </section>

      <section className="card">
        <h2>Lingguhang ulat (Tagalog)</h2>
        <p className="note">
          Draft translation from fixed templates. It is not yet reviewed by a bilingual speaker.
        </p>
        <Claims claims={digest.claims} field="text_tl" />
      </section>

      <section className="card">
        <h2>SMS form</h2>
        <p className="note">
          {digest.sms.length} of 160 characters.
        </p>
        <div className="sms">{digest.sms}</div>
      </section>

      <section className="card">
        <h2>Claims and sources</h2>
        <p className="note">
          Every claim carries the DA daily price rows it was computed from. Open a row
          to see each printed price and page.
        </p>
        <table>
          <thead>
            <tr>
              <th>Claim</th>
              <th>Kind</th>
              <th>Text</th>
              <th>Source pages</th>
            </tr>
          </thead>
          <tbody>
            {digest.claims.map((claim) => (
              <tr key={claim.claim_id}>
                <td><span className="tag">[{claim.claim_id}]</span></td>
                <td>{KIND_LABEL[claim.kind] ?? claim.kind}</td>
                <td>{claim.text_en}</td>
                <td>
                  {sourcePages(claim).map((page) => (
                    <div key={page.page}>
                      p.{page.page}: {page.count} rows, {page.first} to {page.last}
                    </div>
                  ))}
                  <details>
                    <summary>Source rows ({claim.evidence.length})</summary>
                    <table>
                      <thead>
                        <tr>
                          <th>Date</th>
                          <th>Page</th>
                          <th>Commodity</th>
                          <th>Specification</th>
                          <th>Unit</th>
                          <th>Price (PHP)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {claim.evidence.map((row, index) => (
                          <tr key={`${claim.claim_id}-${row.doc_id}-${index}`}>
                            <td>{row.doc_date}</td>
                            <td>{row.source_page}</td>
                            <td>{row.commodity}</td>
                            <td>{row.specification || "-"}</td>
                            <td>{row.unit}</td>
                            <td>{row.price_php}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </details>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <footer>
        <p>
          Source: Department of Agriculture daily price data,{" "}
          <a href="https://www.da.gov.ph/price-monitoring/">da.gov.ph/price-monitoring</a>.
          Palengke is an independent, non-commercial research project and is not
          affiliated with DA, DTI or PSA.
        </p>
        <p>
          Digest built {digest.generated_at}. The daily workflow rebuilds the
          digest every day at 06:00 Manila time and commits only when a claim or a
          price changed, so this time shows the last content change. Freshness is
          the time from the latest DA edition date to this digest.
        </p>
      </footer>
    </main>
  );
}

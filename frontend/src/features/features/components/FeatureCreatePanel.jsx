const FOCUS_ROWS = [
  ["functional", "Functional"],
  ["ui", "UI validations"],
  ["e2e", "End-to-end"],
  ["api", "API"],
  ["nfr", "Edge & reliability"],
];

// Each card turns a source on; its fields open in the matching panel below the cards.
const SOURCES = [
  ["f-jira-tickets", "Jira tickets", "A whole epic or single stories", <span key="s" className="fc-chip" id="fc-jira-state"></span>],
  ["fc-src-docs", "Documents", "PRD, HLD, LLD, architecture"],
  ["fc-src-links", "Links and text", "Confluence, Figma or pasted text"],
  ["fc-src-sheet", "Test sheet", "Cases you already keep in CSV or XLSX"],
];

/** New feature: pick sources, adjust the test mix, generate. */
export default function FeatureCreatePanel() {
  return (
    <div id="feature-create-page" className="stage-page create-feature-form" hidden>
      <div className="stage-header">
        <button className="ghost" id="feature-create-back">All features</button>
      </div>
      <div className="card">
        <h2>New feature</h2>
        <div className="sub">Choose what wardenIQ should read, adjust the test mix if you want, then generate.</div>
        <select id="f-project" hidden></select>
        <div id="fc-form">
          <ol className="fc-steps">
            <li><button type="button" id="fc-step-1" aria-current="step"><b>1</b> Sources</button></li>
            <li><button type="button" id="fc-step-2"><b>2</b> Test mix <span className="muted">(optional)</span></button></li>
          </ol>
          <div className="fc-layout">
            <div className="fc-main">
              <section id="fc-step-sources">
                <label htmlFor="f-name">Feature name</label>
                <input id="f-name" placeholder="e.g. Checkout payment" />

                <h3 className="fc-h">Where should the tests come from?</h3>
                <div className="fc-sources">
                  {SOURCES.map(([id, title, hint, extra]) => (
                    <label className="fc-source" htmlFor={id} key={id}>
                      <input type="checkbox" id={id} />
                      <span className="fc-source-title">{title}{extra}</span>
                      <span className="muted">{hint}</span>
                    </label>
                  ))}
                </div>

                <div className="fc-panel" id="fc-panel-jira" hidden>
                  <div className="muted">Tick an epic to read all of its tickets, or tick single tickets.</div>
                  <div id="f-jira-picker" className="jira-picker"></div>
                  <label htmlFor="f-jira-comments" className="fc-check">
                    <input type="checkbox" id="f-jira-comments" />
                    Include ticket comments
                  </label>
                </div>

                <div className="fc-panel" id="fc-panel-docs" hidden>
                  <label htmlFor="f-file">Upload documents <span className="muted">(PDF, DOCX, MD, TXT; several at once is fine)</span></label>
                  <input type="file" id="f-file" accept=".pdf,.docx,.md,.txt,.markdown" multiple />
                  <div className="muted fc-note" id="f-filelist"></div>
                  <div className="muted fc-note">Links inside PDFs (and their sub-links) are fetched too, public web only.</div>
                </div>

                <div className="fc-panel" id="fc-panel-links" hidden>
                  <label htmlFor="f-confluence">Confluence page links <span className="muted">(one per line; child pages included)</span></label>
                  <textarea id="f-confluence" rows="2" placeholder="https://your-org.atlassian.net/wiki/spaces/…/pages/123456/…"></textarea>
                  <label htmlFor="f-figma">Figma design links <span className="muted">(one per line; needs a Figma token in Configuration)</span></label>
                  <textarea id="f-figma" rows="2" placeholder="https://www.figma.com/design/<key>/…"></textarea>
                  <label htmlFor="f-text">Requirement text</label>
                  <textarea id="f-text" placeholder="Paste requirements, acceptance criteria or extra context"></textarea>
                </div>

                <div className="fc-panel" id="fc-panel-sheet" hidden>
                  <label htmlFor="f-sheet">Test sheet <span className="muted">(CSV or XLSX)</span></label>
                  <input type="file" id="f-sheet" accept=".csv,.xlsx,.xlsm,.tsv" />
                  <div className="muted fc-note">
                    Each row is scored against this feature: matches join the generated suite, the rest stay in the project library.{" "}
                    <a href="#" id="f-sheet-template">Download template</a>
                  </div>
                </div>

                <details className="fc-advanced">
                  <summary>Advanced: link this feature to a Jira epic for PR matching</summary>
                  <div className="feature-create-fields">
                    <div>
                      <label htmlFor="f-key">Linked epic</label>
                      <select id="f-key">
                        <option value="">No Jira epic</option>
                      </select>
                    </div>
                    <div>
                      <label htmlFor="f-match-key">PR match tag</label>
                      <input id="f-match-key" placeholder="e.g. HOLDS" />
                    </div>
                  </div>
                  <div className="feature-create-jira-status" id="f-key-status"></div>
                </details>

                <button type="button" className="ghost fc-next" id="fc-next">Continue to test mix</button>
              </section>

              <section id="fc-step-mix" hidden>
                <h3 className="fc-h">Test mix</h3>
                <div className="muted">How much weight each kind of test gets, not a fixed count. Leave it as it is for a balanced suite.</div>
                <div id="focus-ctrl" className="focus-panel">
                  {FOCUS_ROWS.map(([t, name]) => (
                    <div className="focus-row" key={t}>
                      <label htmlFor={`foc-${t}`}>{name}</label>
                      <input className="focus-range" type="range" min="0" max="100" defaultValue="20" id={`foc-${t}`} />
                      <b className="focus-value" id={`foc-${t}-v`}>20%</b>
                    </div>
                  ))}
                  <div className="focus-total">
                    <span>Changing one kind takes from or gives to the largest other kind first.</span>
                    <span>Total <b id="foc-total">100%</b></span>
                  </div>
                </div>
                <button type="button" className="ghost fc-next" id="fc-back">Back to sources</button>
              </section>
            </div>

            <aside className="fc-rail">
              <h3 className="fc-h">What wardenIQ will read</h3>
              <ul className="fc-summary" id="fc-summary"></ul>
              <div className="muted fc-note" id="f-cost-estimate"></div>
              <button className="go" id="f-go">Generate test cases</button>
              <div className="muted fc-note" id="f-status"></div>
            </aside>
          </div>
        </div>

        <section id="fc-run" className="fc-run" hidden>
          <div>
            <h3 className="fc-h" id="fc-run-title">Generating test cases</h3>
            <div className="fc-bar"><span id="fc-run-bar"></span></div>
            <ol className="fc-run-steps" id="fc-run-steps"></ol>
            <div className="fc-note" id="fc-run-result"></div>
            <div className="fc-run-actions">
              <button type="button" className="go" id="fc-open" hidden>Open the test cases</button>
              <button type="button" className="go" id="fc-retry" hidden>Retry</button>
              <button type="button" className="ghost" id="fc-again" hidden></button>
            </div>
            <details className="fc-advanced">
              <summary>Technical log</summary>
              <div className="job-log" id="f-log"></div>
            </details>
          </div>
          <aside className="fc-rail" id="fc-coverage" hidden></aside>
        </section>
      </div>
    </div>
  );
}

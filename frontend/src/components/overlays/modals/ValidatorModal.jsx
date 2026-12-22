import "./modal css/validator-modal.css";

// Each card turns a source on; its fields open in the matching panel below the cards.
const VERSION_SOURCES = [
  ["vm-jira-tickets", "Jira tickets", "Re-read the epic or tickets"],
  ["vm-src-docs", "Documents", "Updated PRD, HLD, LLD files"],
  ["vm-src-links", "Links and text", "Confluence, Figma or pasted text"],
];

/**
 * ValidatorModal
 *
 * UI-only redesign.
 * Existing upload/versioning logic continues to use the same element IDs.
 */
export default function ValidatorModal() {
  const handleClose = () => {
    document.getElementById("vm-cancel")?.click();
  };

  return (
    <div
      className="modal validator-modal-overlay"
      id="vmodal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="validator-modal-title"
    >
      <div className="validator-modal-dialog">
        {/* =====================================================
            HEADER
        ====================================================== */}
        <div className="validator-modal-header">
          <div className="validator-modal-heading">
            <div className="validator-modal-icon">
              <svg
                viewBox="0 0 24 24"
                width="18"
                height="18"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M12 3v12" />
                <path d="m7 10 5 5 5-5" />
                <path d="M5 21h14" />
              </svg>
            </div>

            <div>
              <span className="validator-modal-eyebrow">
                REQUIREMENT VERSION
              </span>

              <h2 id="validator-modal-title">
                Upload new version
              </h2>

              <div
                className="validator-modal-feature"
                id="vm-feat"
              />
            </div>
          </div>

          <button
            type="button"
            className="validator-modal-close"
            onClick={handleClose}
            aria-label="Close upload new version dialog"
            title="Close"
          >
            <svg
              viewBox="0 0 24 24"
              width="17"
              height="17"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M18 6 6 18" />
              <path d="m6 6 12 12" />
            </svg>
          </button>
        </div>

        {/* =====================================================
            BODY
        ====================================================== */}
        <div className="validator-modal-body">
          <section className="validator-form-section">
            <div className="validator-section-heading">
              <div>
                <h3>Where does the new version come from?</h3>
                <p>Pick one or more. The cases are compared with the current version.</p>
              </div>
            </div>
            <div className="fc-sources">
              {VERSION_SOURCES.map(([id, title, hint]) => (
                <label className="fc-source" htmlFor={id} key={id}>
                  <input type="checkbox" id={id} />
                  <span className="fc-source-title">{title}</span>
                  <span className="muted">{hint}</span>
                </label>
              ))}
            </div>

            <div className="fc-panel" id="vm-panel-jira" hidden>
              <div className="muted">Starts from the tickets the last version used. Tick or untick to change them.</div>
              <div id="vm-jira-picker" className="jira-picker"></div>
              <label htmlFor="vm-jira-comments" className="fc-check">
                <input type="checkbox" id="vm-jira-comments" />
                Include ticket comments
              </label>
            </div>

            <div className="fc-panel" id="vm-panel-docs" hidden>
              <div className="validator-field">
                <label htmlFor="vm-file">
                  Modified documents
                </label>

                <input
                  type="file"
                  id="vm-file"
                  multiple
                  accept=".pdf,.docx,.md,.txt,.markdown"
                  className="validator-file-input"
                />

                <div className="validator-field-hint">
                  <svg
                    viewBox="0 0 24 24"
                    width="14"
                    height="14"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <circle cx="12" cy="12" r="9" />
                    <path d="M12 11v5" />
                    <path d="M12 8h.01" />
                  </svg>

                  <span>
                    Links inside PDFs and their sub-links are fetched
                    automatically when publicly accessible.
                  </span>
                </div>
              </div>
            </div>

            <div className="fc-panel" id="vm-panel-links" hidden>
              <div className="validator-source-grid">
                {/* Confluence */}
                <div className="validator-field">
                  <label htmlFor="vm-confluence">
                    <span className="validator-label-icon confluence">
                      <svg
                        viewBox="0 0 24 24"
                        width="14"
                        height="14"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <path d="M8 4h8l4 4v12H4V4z" />
                        <path d="M16 4v5h5" />
                      </svg>
                    </span>

                    Confluence pages
                  </label>

                  <textarea
                    id="vm-confluence"
                    rows="2"
                    placeholder="https://your-org.atlassian.net/wiki/..."
                  />

                  <span className="validator-input-note">
                    One link per line · child pages included
                  </span>
                </div>

                {/* Figma */}
                <div className="validator-field">
                  <label htmlFor="vm-figma">
                    <span className="validator-label-icon figma">
                      <svg
                        viewBox="0 0 24 24"
                        width="14"
                        height="14"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.8"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        aria-hidden="true"
                      >
                        <circle cx="8" cy="6" r="3" />
                        <circle cx="16" cy="6" r="3" />
                        <circle cx="8" cy="12" r="3" />
                        <circle cx="16" cy="12" r="3" />
                        <circle cx="8" cy="18" r="3" />
                      </svg>
                    </span>

                    Figma designs
                  </label>

                  <textarea
                    id="vm-figma"
                    rows="2"
                    placeholder="https://www.figma.com/file/<key>/..."
                  />

                  <span className="validator-input-note">
                    One link per line · requires Figma token
                  </span>
                </div>
              </div>
              <div className="validator-field">
                <label htmlFor="vm-text">Requirement text</label>
                <textarea id="vm-text" placeholder="Paste the updated requirement text here..." />
              </div>
            </div>
          </section>

          {/* VERSION MODE */}
          <section className="validator-version-mode">
            <label
              htmlFor="vm-replace"
              className="validator-version-option"
            >
              <input
                type="checkbox"
                id="vm-replace"
              />

              <span className="validator-checkbox-ui">
                <svg
                  viewBox="0 0 24 24"
                  width="13"
                  height="13"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.4"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="m5 12 4 4L19 6" />
                </svg>
              </span>

              <span className="validator-version-copy">
                <strong>
                  Replace current version
                </strong>

                <span>
                  Regenerate the current version instead of creating a new
                  version.
                </span>
              </span>
            </label>

            <div className="validator-version-help">
              <div>
                <span className="validator-version-dot new" />

                <p>
                  <strong>New version</strong>{" "}
                  keeps valid cases, retires obsolete cases and adds new ones
                  while preserving history.
                </p>
              </div>

              <div>
                <span className="validator-version-dot replace" />

                <p>
                  <strong>Replace</strong>{" "}
                  regenerates the current version from scratch.
                </p>
              </div>
            </div>
          </section>

          {/* EXISTING STATUS / ERROR TARGET */}
          <div
            id="vm-msg"
            className="validator-modal-message"
          />
        </div>

        {/* =====================================================
            FOOTER
        ====================================================== */}
        <div className="validator-modal-footer">
          <button
            className="ghost validator-cancel-btn"
            id="vm-cancel"
            type="button"
          >
            Cancel
          </button>

          <button
            className="go validator-create-btn"
            id="vm-go"
            type="button"
          >
            <svg
              viewBox="0 0 24 24"
              width="15"
              height="15"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M12 3v12" />
              <path d="m7 10 5 5 5-5" />
              <path d="M5 21h14" />
            </svg>

            <span>Create version</span>
          </button>
        </div>
      </div>
    </div>
  );
}
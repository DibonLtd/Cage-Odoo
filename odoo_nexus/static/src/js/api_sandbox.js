/**
 * API Test Sandbox — browser-side HTTP test runner.
 * Watches for #api-sandbox-container and renders the test UI.
 * On Send: fetches bearer token via RPC, then makes a real fetch() call.
 */
odoo.define('@api_agent/js/api_sandbox', [], function (require) {
    "use strict";

    try { console.log('[api_sandbox] module loaded'); } catch (e) {}

    // ---- RPC helper ----
    function callKw(model, method, args, kwargs) {
        return fetch('/web/dataset/call_kw', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                jsonrpc: '2.0',
                method: 'call',
                id: Math.floor(Math.random() * 1e9),
                params: { model: model, method: method, args: args || [], kwargs: kwargs || {} },
            }),
        })
        .then(function (r) { return r.json(); })
        .then(function (d) {
            if (d.error) {
                throw new Error(
                    (d.error.data && d.error.data.message) ||
                    d.error.message || 'RPC error'
                );
            }
            return d.result;
        });
    }

    // ---- DOM reading helpers ----

    /** Read text from a computed/char field span in the form. */
    function readFieldText(name) {
        var el = document.querySelector('[name="' + name + '"] span.o_field_char span') ||
                 document.querySelector('[name="' + name + '"] span.o_field_char') ||
                 document.querySelector('[name="' + name + '"] .o_field_widget span') ||
                 document.querySelector('[name="' + name + '"] span');
        return el ? el.textContent.trim() : '';
    }

    /** Read integer value from a hidden int field span. */
    function readIntField(name) {
        var el = document.querySelector('[name="' + name + '"] span');
        if (!el) {
            // fallback: look for the raw text in the field div
            el = document.querySelector('[name="' + name + '"]');
        }
        if (!el) return 0;
        return parseInt(el.textContent.trim(), 10) || 0;
    }

    /** Read value from an ACE editor widget, with textarea fallback. */
    function readAceField(name) {
        var aceEl = document.querySelector('[name="' + name + '"] .ace_editor');
        if (aceEl && window.ace) {
            try { return window.ace.edit(aceEl).getValue(); } catch (e) {}
        }
        var ta = document.querySelector('[name="' + name + '"] textarea');
        return ta ? ta.value : '';
    }

    /** Read URL — handles both anchor href and plain char span. */
    function readUrlField(name) {
        var a = document.querySelector('[name="' + name + '"] a[href]');
        if (a) return a.getAttribute('href') || a.textContent.trim();
        return readFieldText(name);
    }

    // ---- Method badge CSS class ----
    var METHOD_CLASSES = {
        GET: 'sb-method-get',
        POST: 'sb-method-post',
        PUT: 'sb-method-put',
        PATCH: 'sb-method-patch',
        DELETE: 'sb-method-delete',
    };

    // ---- Render sandbox UI into the container div ----
    function renderSandbox(container) {
        if (container.getAttribute('data-sb-rendered') === '1') return;
        container.setAttribute('data-sb-rendered', '1');

        container.innerHTML = [
            '<div class="sb-toolbar">',
            '  <button id="sb-send-btn" class="btn btn-primary">&#9654; Send Request</button>',
            '  <button id="sb-clear-btn" class="btn btn-outline-secondary ms-2">Clear</button>',
            '  <span id="sb-status-badge" class="ms-3"></span>',
            '</div>',
            '<div id="sb-response-section">',
            '  <div id="sb-response-header">',
            '    <span class="fw-semibold">Response</span>',
            '    <button id="sb-copy-btn" class="btn btn-sm btn-outline-secondary">Copy</button>',
            '  </div>',
            '  <pre id="sb-response-body"></pre>',
            '</div>',
        ].join('');

        document.getElementById('sb-send-btn').addEventListener('click', doSend);
        document.getElementById('sb-clear-btn').addEventListener('click', doClear);
        document.getElementById('sb-copy-btn').addEventListener('click', doCopy);

        try { console.log('[api_sandbox] UI rendered into #api-sandbox-container'); } catch (e) {}
    }

    // ---- Send request ----
    function doSend() {
        var sendBtn = document.getElementById('sb-send-btn');
        if (!sendBtn || sendBtn.disabled) return;

        var epId   = readIntField('endpoint_id_val');
        var userId = readIntField('api_user_id_val');
        var url    = readUrlField('request_url');
        var method = (readFieldText('http_method') || 'GET').toUpperCase();

        try { console.log('[api_sandbox] Send: epId=%d userId=%d method=%s url=%s', epId, userId, method, url); } catch (e) {}

        if (!epId) {
            showStatus('warning', '&#9888; Select an endpoint first.');
            return;
        }
        if (!url) {
            showStatus('warning', '&#9888; Request URL is empty. Select an endpoint first.');
            return;
        }

        sendBtn.disabled = true;
        showStatus('info', 'Sending\u2026');

        // Get bearer token from server (not exposed in DOM for security)
        callKw('api.sandbox', 'get_request_config', [[], epId, userId], {})
        .then(function (cfg) {
            var headers = { 'Content-Type': 'application/json' };
            if (cfg && cfg.bearer_token) {
                headers['Authorization'] = 'Bearer ' + cfg.bearer_token;
            }

            // Merge extra custom headers
            var extraText = readAceField('custom_headers');
            try {
                var extra = JSON.parse(extraText || '{}');
                Object.assign(headers, extra);
            } catch (e) { /* ignore invalid JSON */ }

            var hasBody = ['POST', 'PUT', 'PATCH'].indexOf(method) !== -1;
            var fetchOpts = { method: method, headers: headers };
            if (hasBody) {
                fetchOpts.body = readAceField('request_body') || '{}';
            }

            var t0 = performance.now();
            return fetch(url, fetchOpts).then(function (res) {
                return res.text().then(function (text) {
                    return { res: res, text: text, elapsed: Math.round(performance.now() - t0) };
                });
            });
        })
        .then(function (data) {
            sendBtn.disabled = false;
            var res     = data.res;
            var elapsed = data.elapsed;
            var text    = data.text;

            // Pretty-print JSON if possible
            try { text = JSON.stringify(JSON.parse(text), null, 2); } catch (e) {}

            var methodClass  = METHOD_CLASSES[method] || '';
            var statusClass  = res.ok ? 'bg-success' : (res.status >= 500 ? 'bg-danger' : 'bg-warning text-dark');

            showStatus('html',
                '<span class="badge ' + methodClass + ' me-1">' + method + '</span>' +
                '<span class="badge ' + statusClass + '">' + res.status + ' ' + res.statusText + '</span>' +
                '<small class="ms-2 text-muted">' + elapsed + ' ms</small>'
            );

            var bodyEl = document.getElementById('sb-response-body');
            if (bodyEl) bodyEl.textContent = text;

            var section = document.getElementById('sb-response-section');
            if (section) section.style.display = '';
        })
        .catch(function (err) {
            sendBtn.disabled = false;
            showStatus('danger', '&#10008; ' + (err && err.message ? err.message : String(err)));
            try { console.error('[api_sandbox] fetch error:', err); } catch (e) {}
        });
    }

    function doClear() {
        var badge   = document.getElementById('sb-status-badge');
        var body    = document.getElementById('sb-response-body');
        var section = document.getElementById('sb-response-section');
        if (badge)   badge.innerHTML = '';
        if (body)    body.textContent = '';
        if (section) section.style.display = 'none';
    }

    function doCopy() {
        var body = document.getElementById('sb-response-body');
        if (!body) return;
        var text = body.textContent;
        if (navigator.clipboard) {
            navigator.clipboard.writeText(text).catch(function () { legacyCopy(text); });
        } else {
            legacyCopy(text);
        }
    }

    function legacyCopy(text) {
        var ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand('copy'); } catch (e) {}
        document.body.removeChild(ta);
    }

    function showStatus(type, html) {
        var badge = document.getElementById('sb-status-badge');
        if (!badge) return;
        if (type === 'html') {
            badge.innerHTML = html;
        } else if (type === 'info') {
            badge.innerHTML = '<span class="badge bg-secondary">' + html + '</span>';
        } else if (type === 'warning') {
            badge.innerHTML = '<span class="badge bg-warning text-dark">' + html + '</span>';
        } else if (type === 'danger') {
            badge.innerHTML = '<span class="badge bg-danger">' + html + '</span>';
        }
    }

    // ---- Lifecycle: watch for #api-sandbox-container in the DOM ----
    function checkNode(node) {
        if (!node || !node.querySelector) return;
        var c = node.querySelector('#api-sandbox-container');
        if (c) renderSandbox(c);
    }

    function startObserver() {
        checkNode(document);
        new MutationObserver(function (muts) {
            muts.forEach(function (m) {
                m.addedNodes.forEach(function (n) {
                    if (n.nodeType === 1) checkNode(n);
                });
                // Also check if container appeared in existing nodes after re-render
                if (m.target && m.target.id === 'api-sandbox-container') {
                    renderSandbox(m.target);
                }
            });
        }).observe(document.body, { childList: true, subtree: true });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', startObserver);
    } else {
        startObserver();
    }
});

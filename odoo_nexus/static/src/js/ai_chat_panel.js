/**
 * AI Chat Panel — Floating assistant for api.endpoint form view.
 * Injects a floating "Ask AI" button + chat panel on endpoint records.
 * Uses debounced MutationObserver + retry loop to handle OWL's async rendering.
 */
odoo.define('@api_agent/js/ai_chat_panel', [], function (require) {
    "use strict";

    try { console.log('[ai_chat_panel] module loaded'); } catch (e) {}

    // ------------------------------------------------------------------ state
    var _floatBtn        = null;
    var _panel           = null;
    var _messagesEl      = null;
    var _inputEl         = null;
    var _loadingEl       = null;
    var _sendBtn         = null;
    var _history         = [];
    var _currentRecordId = null;
    var _busy            = false;
    var _checkTimer      = null;
    var _retryCount      = 0;

    // ------------------------------------------------------------------ RPC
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
        .then(function (res) { return res.json(); })
        .then(function (data) {
            if (data.error) {
                throw new Error(
                    (data.error.data && data.error.data.message) ||
                    data.error.message || 'RPC error'
                );
            }
            return data.result;
        });
    }

    // ------------------------------------------------------------------ detection helpers
    /**
     * Extract numeric record ID using multiple strategies.
     */
    function extractRecordId() {
        // Strategy 1 — Odoo 19 SPA URL: /odoo/<slug>/<id>
        var m = window.location.pathname.match(/\/odoo\/[^/]+\/(\d+)/);
        if (m) return parseInt(m[1], 10);
        // Strategy 2 — bare trailing number
        m = window.location.pathname.match(/\/(\d+)\/?$/);
        if (m) return parseInt(m[1], 10);
        // Strategy 3 — OWL form data-res-id attribute
        var formEl = document.querySelector('.o_form_view[data-res-id]');
        if (formEl) return parseInt(formEl.getAttribute('data-res-id'), 10) || null;
        return null;
    }

    /**
     * True when the api.endpoint form is in the DOM (full features available).
     */
    function isOnEndpointForm() {
        return !!(
            document.querySelector('[name="full_endpoint_url"]') ||
            document.querySelector('[name="use_custom_code"]')
        );
    }

    /**
     * True when the API Agent module is the active app (any page within the module).
     * Expanded to detect API Agent pages more reliably.
     */
    function isOnApiAgentPage() {
        var url = window.location.pathname;
        
        // Check for API-related URLs
        if (url.indexOf('/api/') !== -1 ||
            url.indexOf('api.endpoint') !== -1 ||
            url.indexOf('api.user') !== -1 ||
            url.indexOf('api_agent') !== -1 ||
            url.indexOf('/api/docs') !== -1 ||
            url.indexOf('/api/v1') !== -1) {
            return true;
        }
        
        // Check the top-bar app title
        var brand = document.querySelector('.o_menu_brand');
        if (brand && /api\s*agent/i.test(brand.textContent)) return true;
        
        // Check for any API Agent-specific element in the DOM
        if (isOnEndpointForm()) return true;
        
        // Check for API user forms
        if (document.querySelector('[name="api_key"]') &&
            document.querySelector('.o_form_view')) return true;
        
        // Check for API endpoint list view
        if (document.querySelector('.o_list_button[name="action_scan_modules"]') ||
            document.querySelector('button[name="action_scan_modules"]')) return true;
        
        // Check for API Agent app in the sidebar/apps menu
        if (document.querySelector('.o_app[data-res_model="api.endpoint"]') ||
            document.querySelector('.o_menu_entry[data-res-model="api.endpoint"]')) return true;
        
        // Check for any element with api-related classes or IDs
        if (document.querySelector('[class*="api_"]') ||
            document.querySelector('[id*="api_"]')) return true;
        
        return false;
    }

    /**
     * True when the URL pattern suggests a record form is loading
     * (OWL may not have finished rendering yet) or is an API docs page.
     */
    function looksLikeEndpointUrl() {
        var url = window.location.pathname;
        return /\/odoo\/[^/]+\/\d+/.test(url) || 
               url.indexOf('/api/docs') !== -1 ||
               url.indexOf('/api/v1') !== -1;
    }

    // ------------------------------------------------------------------ DOM builders
    var _onEndpointForm = false;  // tracks whether we have endpoint context

    function buildFloatButton() {
        var btn = document.createElement('button');
        btn.id = 'ai-chat-float-btn';
        btn.innerHTML = '&#129302; Ask AI';
        btn.title = 'Open AI assistant';
        btn.addEventListener('click', function () {
            if (_panel) {
                _panel.classList.toggle('ai-chat-open');
                if (_panel.classList.contains('ai-chat-open') && _inputEl) {
                    _inputEl.focus();
                }
            }
        });
        return btn;
    }

    function buildPanel() {
        var panel = document.createElement('div');
        panel.id = 'ai-chat-panel';

        // Header
        var header = document.createElement('div');
        header.id = 'ai-chat-header';
        var title = document.createElement('span');
        title.id = 'ai-chat-header-title';
        title.innerHTML = '&#129302; AI Assistant';
        var closeBtn = document.createElement('button');
        closeBtn.id = 'ai-chat-close-btn';
        closeBtn.innerHTML = '&times;';
        closeBtn.title = 'Close';
        closeBtn.addEventListener('click', function () { panel.classList.remove('ai-chat-open'); });
        header.appendChild(title);
        header.appendChild(closeBtn);
        panel.appendChild(header);

        // Quick actions — shown depend on context (endpoint form vs general page)
        var qa = document.createElement('div');
        qa.id = 'ai-chat-quick-actions';
        var endpointQuickActions = [
            { label: '&#128196; Explain Code',   msg: 'Explain the current custom code in detail. Describe what each part does.' },
            { label: '&#128295; Fix Errors',      msg: 'The last test result has errors or failures. Analyse them and provide a fixed version of the custom code.' },
            { label: '&#9654; Run &amp; Explain', msg: '__RUN_TEST__' },
        ];
        var globalQuickActions = [
            { label: '&#128196; List Endpoints',   msg: 'List all active API endpoints in this module and their HTTP methods.' },
            { label: '&#128295; Help with Auth',   msg: 'Explain how to authenticate API requests using Bearer tokens in this module.' },
            { label: '&#9654; Generate Code',      msg: 'How do I write a custom execute() function for an API endpoint?' },
        ];
        function rebuildQuickActions(onForm) {
            qa.innerHTML = '';
            var items = onForm ? endpointQuickActions : globalQuickActions;
            items.forEach(function (item) {
                var qb = document.createElement('button');
                qb.className = 'ai-quick-btn';
                qb.innerHTML = item.label;
                (function (msg) {
                    qb.addEventListener('click', function () { sendMessage(msg); });
                }(item.msg));
                qa.appendChild(qb);
            });
        }
        rebuildQuickActions(false);
        panel.appendChild(qa);

        // Messages area
        var msgs = document.createElement('div');
        msgs.id = 'ai-chat-messages';
        panel.appendChild(msgs);
        _messagesEl = msgs;

        // Loading indicator
        var loading = document.createElement('div');
        loading.id = 'ai-chat-loading';
        loading.textContent = 'AI is thinking';
        panel.appendChild(loading);
        _loadingEl = loading;

        // Input row
        var inputRow = document.createElement('div');
        inputRow.id = 'ai-chat-input-row';

        var textarea = document.createElement('textarea');
        textarea.id = 'ai-chat-input';
        textarea.placeholder = 'Ask anything about this endpoint\u2026';
        textarea.rows = 1;
        textarea.addEventListener('keydown', function (e) {
            if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                doSend();
            }
        });
        textarea.addEventListener('input', function () {
            this.style.height = 'auto';
            this.style.height = Math.min(this.scrollHeight, 100) + 'px';
        });
        inputRow.appendChild(textarea);
        _inputEl = textarea;

        var sendBtn = document.createElement('button');
        sendBtn.id = 'ai-chat-send-btn';
        sendBtn.innerHTML = '&#10148;';
        sendBtn.title = 'Send (Enter)';
        sendBtn.addEventListener('click', doSend);
        inputRow.appendChild(sendBtn);
        _sendBtn = sendBtn;

        panel.appendChild(inputRow);
        return panel;
    }

    // ------------------------------------------------------------------ messages
    function markdownToHtml(text) {
        var escaped = text
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        escaped = escaped.replace(/```[\w]*\n?([\s\S]*?)```/g, function (_, code) {
            return '<pre><code>' + code.trim() + '</code></pre>';
        });
        escaped = escaped.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
        escaped = escaped.replace(/`([^`]+)`/g, '<code>$1</code>');
        var parts = escaped.split(/(<pre>[\s\S]*?<\/pre>)/);
        for (var i = 0; i < parts.length; i++) {
            if (!parts[i].startsWith('<pre>')) {
                parts[i] = parts[i].replace(/\n/g, '<br>');
            }
        }
        return parts.join('');
    }

    function appendMessage(role, text, extractedCode) {
        if (!_messagesEl) return;
        var wrap = document.createElement('div');
        wrap.className = 'ai-msg ai-msg-' + role;
        if (role === 'assistant') {
            wrap.innerHTML = markdownToHtml(text);
            if (extractedCode) {
                var applyBtn = document.createElement('button');
                applyBtn.className = 'ai-apply-code-btn';
                applyBtn.textContent = 'Apply to Custom Code';
                var snap = extractedCode;
                applyBtn.addEventListener('click', function () { applyCode(snap); });
                wrap.appendChild(document.createElement('br'));
                wrap.appendChild(applyBtn);
            }
        } else {
            wrap.textContent = text;
        }
        _messagesEl.appendChild(wrap);
        _messagesEl.scrollTop = _messagesEl.scrollHeight;
    }

    function setLoading(active) {
        _busy = active;
        if (_loadingEl) { _loadingEl.classList.toggle('ai-loading-active', active); }
        if (_sendBtn) { _sendBtn.disabled = active; }
    }

    // ------------------------------------------------------------------ send / apply
    function doSend() {
        if (!_inputEl) return;
        var text = (_inputEl.value || '').trim();
        if (!text) return;
        _inputEl.value = '';
        _inputEl.style.height = 'auto';
        sendMessage(text);
    }

    function sendMessage(text) {
        if (_busy) return;

        var displayText = text === '__RUN_TEST__' ? '\u25b6 Run test & explain result' : text;
        appendMessage('user', displayText);
        if (_history.length >= 20) { _history = _history.slice(_history.length - 18); }
        _history.push({ role: 'user', content: displayText });
        setLoading(true);
        var historyToSend = _history.slice(0, _history.length - 1);

        var rpcPromise;
        if (_onEndpointForm) {
            // Full endpoint-context chat — record ID required
            _currentRecordId = _currentRecordId || extractRecordId();
            if (!_currentRecordId) {
                setLoading(false);
                appendMessage('assistant',
                    'Please save the record first \u2014 a numeric ID must appear in the URL before the AI can access this endpoint\u2019s context.');
                return;
            }
            rpcPromise = callKw('api.endpoint', 'action_ai_chat',
                [[_currentRecordId], text], { history: historyToSend });
        } else {
            // Module-wide general chat — no record ID needed
            var ctxInfo = { page_title: document.title, url: window.location.pathname };
            rpcPromise = callKw('api.endpoint', 'chat_global',
                [[], text], { history: historyToSend, context_info: ctxInfo });
        }

        rpcPromise
        .then(function (result) {
            setLoading(false);
            if (!result) { appendMessage('assistant', 'No response received from the server.'); return; }
            var reply = result.response || '(empty response)';
            var code  = result.extracted_code || null;
            _history.push({ role: 'assistant', content: reply });
            appendMessage('assistant', reply, code);
        })
        .catch(function (err) {
            setLoading(false);
            appendMessage('assistant', 'Error: ' + (err && err.message ? err.message : String(err)));
        });
    }

    function applyCode(code) {
        _currentRecordId = _currentRecordId || extractRecordId();
        if (!_currentRecordId) return;
        if (!window.confirm('Apply this code to the Custom Code field and reload?')) return;
        callKw('api.endpoint', 'write', [[_currentRecordId], { custom_code: code, use_custom_code: true }], {})
        .then(function () { window.location.reload(); })
        .catch(function (err) { alert('Failed to apply code: ' + (err && err.message ? err.message : String(err))); });
    }

    // ------------------------------------------------------------------ lifecycle
    function injectUI(onEndpointForm) {
        if (_floatBtn) return;
        _onEndpointForm  = !!onEndpointForm;
        _currentRecordId = onEndpointForm ? extractRecordId() : null;
        _history = [];
        _floatBtn = buildFloatButton();
        _panel    = buildPanel();
        document.body.appendChild(_panel);
        document.body.appendChild(_floatBtn);
        try { console.log('[ai_chat_panel] injecting UI, onEndpointForm=' + _onEndpointForm + ' record_id=', _currentRecordId); } catch (e) {}

        if (onEndpointForm) {
            appendMessage('assistant',
                'Hello! I\u2019m your API endpoint assistant.\n\n' +
                'I can **explain** the custom code, **fix errors**, **run** the test and interpret results, ' +
                'or **write** new code.\n\nUse the quick-action buttons or type below.'
            );
        } else {
            appendMessage('assistant',
                'Hello! I\u2019m your API Agent assistant.\n\n' +
                'I can help you with **endpoints**, **authentication**, **custom code**, and more.\n\n' +
                'Open an endpoint record for full code-editing capabilities.'
            );
        }
    }

    /**
     * Called when URL changes or DOM mutates — updates panel context
     * (e.g. user navigated from a list page into an endpoint form).
     */
    function refreshContext() {
        if (!_floatBtn) return;
        var nowOnForm = isOnEndpointForm();
        if (nowOnForm === _onEndpointForm) return;
        _onEndpointForm  = nowOnForm;
        _currentRecordId = nowOnForm ? extractRecordId() : null;
        _history = [];
        // Rebuild quick-action buttons for the new context
        var qa = document.getElementById('ai-chat-quick-actions');
        if (qa) {
            qa.innerHTML = '';
            var endpointActions = [
                { label: '&#128196; Explain Code',   msg: 'Explain the current custom code in detail. Describe what each part does.' },
                { label: '&#128295; Fix Errors',      msg: 'The last test result has errors or failures. Analyse them and provide a fixed version of the custom code.' },
                { label: '&#9654; Run &amp; Explain', msg: '__RUN_TEST__' },
            ];
            var globalActions = [
                { label: '&#128196; List Endpoints',  msg: 'List all active API endpoints in this module and their HTTP methods.' },
                { label: '&#128295; Help with Auth',  msg: 'Explain how to authenticate API requests using Bearer tokens in this module.' },
                { label: '&#9654; Generate Code',     msg: 'How do I write a custom execute() function for an API endpoint?' },
            ];
            (nowOnForm ? endpointActions : globalActions).forEach(function (item) {
                var qb = document.createElement('button');
                qb.className = 'ai-quick-btn';
                qb.innerHTML = item.label;
                (function (msg) { qb.addEventListener('click', function () { sendMessage(msg); }); }(item.msg));
                qa.appendChild(qb);
            });
        }
        // Re-greet for the new context
        if (_messagesEl) { _messagesEl.innerHTML = ''; }
        if (nowOnForm) {
            appendMessage('assistant', 'You\u2019re now viewing an endpoint record. I can **explain**, **fix**, and **write** custom code for you.');
        } else {
            appendMessage('assistant', 'You\u2019ve left the endpoint form. I\u2019m still here for general API Agent questions!');
        }
        try { console.log('[ai_chat_panel] context refreshed: onEndpointForm=' + nowOnForm); } catch (e) {}
    }

    function teardown() {
        if (_floatBtn) { try { _floatBtn.remove(); } catch (e) {} _floatBtn = null; }
        if (_panel)    { try { _panel.remove();    } catch (e) {} _panel    = null; }
        _messagesEl = null; _inputEl = null; _loadingEl = null; _sendBtn = null;
        _history = []; _currentRecordId = null; _busy = false; _retryCount = 0;
    }

    // ------------------------------------------------------------------ check loop
    var _lastUrl = '';

    /**
     * Core state check.
     * • On any API Agent page + not injected → inject (with correct context)
     * • Injected, context changed (list↔form) → refreshContext
     * • Left API Agent module entirely → teardown
     * • URL looks like a record form but OWL hasn't rendered yet → retry
     */
    function runCheck() {
        var onAgentPage = isOnApiAgentPage();
        var onForm      = isOnEndpointForm();
        try { console.log('[ai_chat_panel] runCheck: onAgent=' + onAgentPage + ' onForm=' + onForm + ' injected=' + !!_floatBtn + ' retry=' + _retryCount); } catch (e) {}

        if (onAgentPage && !_floatBtn) {
            injectUI(onForm);
            _retryCount = 0;
        } else if (onAgentPage && _floatBtn) {
            // Already injected — update context if it changed (form↔non-form)
            refreshContext();
        } else if (!onAgentPage && _floatBtn) {
            teardown();
        } else if (!onAgentPage && !_floatBtn && looksLikeEndpointUrl()) {
            // OWL hasn't rendered the API Agent content yet — retry
            if (_retryCount < 20) {
                _retryCount++;
                _checkTimer = setTimeout(runCheck, 400);
            } else {
                try { console.log('[ai_chat_panel] max retries reached'); } catch (e) {}
                _retryCount = 0;
            }
        } else if (!looksLikeEndpointUrl()) {
            _retryCount = 0;
        }
    }

    /** Debounce: collapse rapid mutation bursts into a single runCheck after 150 ms. */
    function scheduleCheck() {
        if (_checkTimer) clearTimeout(_checkTimer);
        _checkTimer = setTimeout(runCheck, 150);
    }

    /**
     * Called whenever the browser URL changes (pushState, replaceState, popstate).
     * Resets retry count so a fresh form gets a full retry budget.
     */
    function onUrlChange() {
        var newUrl = window.location.pathname;
        if (newUrl !== _lastUrl) {
            _lastUrl = newUrl;
            _retryCount = 0;
            try { console.log('[ai_chat_panel] URL changed → ' + newUrl); } catch (e) {}
        }
        scheduleCheck();
    }

    function startObserver() {
        // Intercept SPA navigation — Odoo uses pushState for forward navigation;
        // popstate alone only fires for back/forward browser buttons.
        var _origPushState    = history.pushState.bind(history);
        var _origReplaceState = history.replaceState.bind(history);
        history.pushState = function () {
            _origPushState.apply(history, arguments);
            onUrlChange();
        };
        history.replaceState = function () {
            _origReplaceState.apply(history, arguments);
            onUrlChange();
        };
        window.addEventListener('popstate', onUrlChange);

        var observer = new MutationObserver(function (mutations) {
            var relevant = mutations.some(function (m) {
                return m.addedNodes.length > 0 || m.removedNodes.length > 0;
            });
            if (relevant) scheduleCheck();
        });
        observer.observe(document.body, { childList: true, subtree: true });

        // Initial run
        _lastUrl = window.location.pathname;
        runCheck();
        
        // Also run check periodically to catch pages that load after initial load
        // This ensures the panel appears when navigating to API Agent pages
        setInterval(function() {
            if (!_floatBtn) {
                runCheck();
            }
        }, 2000);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', startObserver);
    } else {
        startObserver();
    }
});

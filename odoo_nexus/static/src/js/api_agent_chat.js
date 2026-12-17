/**
 * API Agent Chat Button - Simple floating chat icon
 * This script creates and handles the floating chat button that appears in the bottom right corner
 */

// Simple fetch-based RPC call
function rpcCall(model, method, args, kwargs) {
    return fetch('/web/dataset/call_kw', {
        method: 'POST',
        headers: { 
            'Content-Type': 'application/json',
            'X-Requested-With': 'XMLHttpRequest'
        },
        body: JSON.stringify({
            jsonrpc: '2.0',
            method: 'call',
            id: Math.floor(Math.random() * 1000000),
            params: {
                model: model,
                method: method,
                args: args || [],
                kwargs: kwargs || {}
            }
        })
    }).then(function(response) {
        return response.json();
    }).then(function(data) {
        if (data.error) {
            throw new Error(data.error.message || JSON.stringify(data.error));
        }
        return data.result;
    });
}

// Chat state
var chatHistory = [];
var _panel = null;
var _floatBtn = null;
var _messagesEl = null;
var _inputEl = null;
var _sendBtn = null;
var _isInitialized = false;

function createChatUI() {
    // Create container
    var container = document.createElement('div');
    container.id = 'api_agent_chat_float_container';
    
    // Create floating button
    _floatBtn = document.createElement('button');
    _floatBtn.id = 'api_agent_chat_float_btn';
    _floatBtn.innerHTML = '&#129302;';
    _floatBtn.title = 'Ask AI Assistant';
    _floatBtn.style.cssText = 'position: fixed; bottom: 20px; right: 20px; width: 60px; height: 60px; ' +
        'z-index: 9999; font-size: 24px; border: none; cursor: pointer; ' +
        'border-radius: 50%; background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white; ' +
        'box-shadow: 0 4px 12px rgba(0,0,0,0.3);';
    
    // Create panel - using CSS variables for dark mode compatibility
    _panel = document.createElement('div');
    _panel.id = 'api_agent_chat_panel';
    _panel.style.cssText = 'display: none; position: fixed; bottom: 90px; right: 20px; ' +
        'width: 380px; height: 500px; z-index: 9999; background: var(--bg-primary, white); ' +
        'border-radius: 12px; overflow: hidden; box-shadow: 0 4px 20px rgba(0,0,0,0.3); ' +
        'color: var(--text-primary, #333); border: 1px solid var(--border-color, #ddd);';
    
    // Header
    var header = document.createElement('div');
    header.style.cssText = 'background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); ' +
        'color: white; padding: 15px; display: flex; justify-content: space-between; align-items: center;';
    
    var title = document.createElement('span');
    title.style.cssText = 'font-weight: bold; font-size: 16px;';
    title.innerHTML = '&#129302; AI Assistant';
    
    var closeBtn = document.createElement('button');
    closeBtn.id = 'api_agent_chat_close_btn';
    closeBtn.innerHTML = 'x';
    closeBtn.style.cssText = 'background: none; border: none; color: white; font-size: 20px; cursor: pointer;';
    
    header.appendChild(title);
    header.appendChild(closeBtn);
    _panel.appendChild(header);
    
    // Messages area
    _messagesEl = document.createElement('div');
    _messagesEl.id = 'api_agent_chat_messages';
    _messagesEl.style.cssText = 'height: 380px; overflow-y: auto; padding: 15px; ' +
        'background: var(--bg-secondary, #f9f9f9);';
    
    // Welcome message
    var welcomeMsg = document.createElement('div');
    welcomeMsg.style.cssText = 'background: var(--bg-tertiary, #e8e8e8); padding: 10px; border-radius: 8px; margin-bottom: 10px; ' +
        'color: var(--text-primary, #333);';
    welcomeMsg.innerHTML = '<p style="margin: 0; font-size: 14px;">Hello! I am your AI Assistant. Ask me anything about API Agent!</p>';
    _messagesEl.appendChild(welcomeMsg);
    _panel.appendChild(_messagesEl);
    
    // Input area
    var inputArea = document.createElement('div');
    inputArea.style.cssText = 'padding: 10px; border-top: 1px solid var(--border-color, #e0e0e0); display: flex; gap: 10px; ' +
        'background: var(--bg-primary, white);';
    
    _inputEl = document.createElement('input');
    _inputEl.type = 'text';
    _inputEl.id = 'api_agent_chat_input';
    _inputEl.placeholder = 'Type your message...';
    _inputEl.style.cssText = 'flex: 1; padding: 10px; border: 1px solid var(--border-color, #ddd); ' +
        'border-radius: 20px; outline: none; background: var(--bg-secondary, #f5f5f5); ' +
        'color: var(--text-primary, #333);';
    
    _sendBtn = document.createElement('button');
    _sendBtn.id = 'api_agent_chat_send_btn';
    _sendBtn.innerHTML = 'Send';
    _sendBtn.className = 'btn btn-primary';
    _sendBtn.style.cssText = 'border-radius: 20px; padding: 8px 15px;';
    
    inputArea.appendChild(_inputEl);
    inputArea.appendChild(_sendBtn);
    _panel.appendChild(inputArea);
    
    // Add to container
    container.appendChild(_floatBtn);
    container.appendChild(_panel);
    
    // Add to body
    document.body.appendChild(container);
    
    // Show container
    container.style.display = 'block';
    
    // Add event listeners
    _floatBtn.addEventListener('click', togglePanel);
    closeBtn.addEventListener('click', closePanel);
    _sendBtn.addEventListener('click', sendMessage);
    _inputEl.addEventListener('keypress', function(e) {
        if (e.key === 'Enter') sendMessage();
    });
    
    // Add dark mode styles dynamically
    addDarkModeStyles();
    
    _isInitialized = true;
}

function addDarkModeStyles() {
    // Create a style element for dark mode
    var style = document.createElement('style');
    style.id = 'api_agent_chat_dark_mode';
    style.textContent = `
        @media (prefers-color-scheme: dark) {
            #api_agent_chat_float_container {
                --bg-primary: #1e1e1e;
                --bg-secondary: #2d2d2d;
                --bg-tertiary: #3d3d3d;
                --text-primary: #e0e0e0;
                --border-color: #444;
            }
            #api_agent_chat_panel {
                background: #1e1e1e !important;
                border-color: #444 !important;
                color: #e0e0e0 !important;
            }
            #api_agent_chat_messages {
                background: #2d2d2d !important;
            }
            #api_agent_chat_messages > div {
                background: #3d3d3d !important;
                color: #e0e0e0 !important;
            }
            #api_agent_chat_input {
                background: #2d2d2d !important;
                border-color: #444 !important;
                color: #e0e0e0 !important;
            }
            #api_agent_chat_input::placeholder {
                color: #888 !important;
            }
            #api_agent_chat_panel > div:last-child {
                background: #1e1e1e !important;
                border-color: #444 !important;
            }
        }
        /* Also support Odoo's dark mode class */
        .o-dark-mode #api_agent_chat_float_container,
        body.o_dark_mode #api_agent_chat_float_container {
            --bg-primary: #1e1e1e;
            --bg-secondary: #2d2d2d;
            --bg-tertiary: #3d3d3d;
            --text-primary: #e0e0e0;
            --border-color: #444;
        }
        .o-dark-mode #api_agent_chat_panel,
        body.o_dark_mode #api_agent_chat_panel {
            background: #1e1e1e !important;
            border-color: #444 !important;
            color: #e0e0e0 !important;
        }
    `;
    document.head.appendChild(style);
}

function togglePanel() {
    if (_panel.style.display === 'none') {
        _panel.style.display = 'block';
    } else {
        _panel.style.display = 'none';
    }
}

function closePanel() {
    _panel.style.display = 'none';
}

function sendMessage() {
    if (!_inputEl || !_inputEl.value.trim()) return;

    var userMessage = _inputEl.value.trim();
    _inputEl.value = '';

    // Add user message to chat
    addMessage(userMessage, 'user');

    // Show loading
    showLoading(true);

    // Call AI chat
    rpcCall('api.endpoint', 'chat_global', [userMessage], { 
        history: chatHistory,
        context_info: { 
            page_title: document.title, 
            url: window.location.pathname 
        }
    }).then(function(response) {
        showLoading(false);
        if (response && response.success) {
            addMessage(response.message || response.response || 'Got response', 'assistant');
        } else {
            addMessage(response.error || 'Sorry, I encountered an error. Please try again.', 'assistant');
        }
    }).catch(function(error) {
        showLoading(false);
        addMessage('Error: ' + error.message, 'assistant');
    });
}

function addMessage(text, role) {
    if (!_messagesEl) return;

    // Add to history
    chatHistory.push({ role: role, content: text });

    var msgDiv = document.createElement('div');
    msgDiv.style.cssText = role === 'user' 
        ? 'background: #e3f2fd; padding: 10px; border-radius: 8px; margin-bottom: 10px; text-align: right; color: #333;'
        : 'background: #f0f0f0; padding: 10px; border-radius: 8px; margin-bottom: 10px; color: #333;';
    
    // Override for dark mode
    var style = document.createElement('style');
    style.textContent = `
        @media (prefers-color-scheme: dark) {
            #api_agent_chat_messages > div[style*="background: #e3f2fd"] {
                background: #1a4a7a !important;
                color: #e0e0e0 !important;
            }
            #api_agent_chat_messages > div[style*="background: #f0f0f0"] {
                background: #3d3d3d !important;
                color: #e0e0e0 !important;
            }
        }
    `;
    document.head.appendChild(style);
    
    msgDiv.innerHTML = '<span style="font-size: 14px;">' + escapeHtml(text) + '</span>';
    
    _messagesEl.appendChild(msgDiv);
    _messagesEl.scrollTop = _messagesEl.scrollHeight;
}

function showLoading(show) {
    if (!_messagesEl) return;

    if (show) {
        var loadingDiv = document.createElement('div');
        loadingDiv.id = 'api_agent_loading';
        loadingDiv.style.cssText = 'background: #f0f0f0; padding: 10px; border-radius: 8px; margin-bottom: 10px; color: #333;';
        loadingDiv.innerHTML = '<span style="font-size: 14px;">Thinking...</span>';
        _messagesEl.appendChild(loadingDiv);
        _messagesEl.scrollTop = _messagesEl.scrollHeight;
    } else {
        var loadingDiv = document.getElementById('api_agent_loading');
        if (loadingDiv) loadingDiv.remove();
    }
}

function escapeHtml(text) {
    var div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
}

// Initialize when DOM is ready
function init() {
    if (_isInitialized) return;
    
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function() {
            createChatUI();
        });
    } else {
        createChatUI();
    }
}

// Start initialization
init();

# Audit Report Agent

A comprehensive auditing and reporting solution for Odoo 17+ that provides deep visibility into system activity, user access, and communications with AI-powered insights.

## Features

### 📋 Three Report Types

1. **System Users Report**
   - List all users with login status
   - Track last login timestamps
   - Display recent chatter messages per user
   - Export to CSV/Excel

2. **Access Rights Matrix**
   - Visual matrix of user permissions
   - CRUD operation tracking (Create, Read, Update, Delete)
   - Group-based access rules
   - Quick identification of over-privileged accounts

3. **Chatter Logs Report**
   - Complete activity timeline with timestamps
   - All system messages and user communications
   - Record associations and model references
   - User activity breakdown and summaries

### 🤖 AI-Powered Insights

- **Multiple AI Providers:**
  - Google Gemini (fast, cost-effective)
  - OpenAI (GPT models)
  - Anthropic Claude (detailed analysis)
  - Mistral AI (privacy-focused)

- **Automatic Analysis:**
  - Identifies security risks
  - Detects over-privileged accounts
  - Flags unusual activity patterns
  - Generates actionable recommendations

### 📤 Export & Distribution

- **Export Formats:**
  - CSV (universal, always available)
  - Excel/XLSX (rich formatting, requires openpyxl)

- **Email Distribution:**
  - Send reports to users or groups
  - Customizable recipient lists
  - Report summaries in email

### 🔒 Security & Compliance

- Role-based access control
- Comprehensive operation logging
- AI service call tracking
- Error categorization and user notifications
- Optional data redaction for external AI services

## Installation

1. **Clone/Copy the module:**
   ```bash
   cp -r audit_report_agent /path/to/odoo/addons/
   ```

2. **Install dependencies:**
   ```bash
   pip install -r audit_report_agent/requirements.txt
   ```

3. **Upgrade Odoo (Developer Mode):**
   - Apps → Update Apps List
   - Search for "Audit Report Agent"
   - Click Install

4. **(Optional) Install Excel support:**
   ```bash
   pip install openpyxl
   # Restart Odoo service
   ```

## Usage

### Generate a Report

1. Navigate to **Audit Agent → Generate Report**
2. Select report type:
   - System Users (with logins & chatter)
   - Access Rights Report
   - Chatter Logs Report
3. Click **Generate**

### View Report

The report form displays multiple tabs:

- **AI Generated Insights** - AI analysis and recommendations
- **System Users** - User list with login info (system_users reports)
- **Access Rights Matrix** - Permission matrix (access_rights reports)
- **Chatter Activity** - Activity timeline (chatter_logs reports)
- **Raw Report Data** - Complete JSON payload
- **AI Summary** - Extended AI analysis

### Export Report

1. Open a report
2. Click **Export CSV** or **Export Excel**
3. File downloads automatically

### AI Summarization

1. Open a report
2. Click **AI Summarize**
3. Wait for AI analysis (5-30 seconds)
4. View results in "AI Generated Insights" tab

### Send via Email

1. Open a report
2. Click **Send Email**
3. Report sent to configured recipients

## Configuration

### AI Provider Setup

1. Navigate to **Audit Agent → Settings** or **AI Providers**
2. Create a new AI Provider configuration:
   - Select provider (Google, OpenAI, Anthropic, Mistral)
   - Enter API credentials
   - Select AI Model

3. Set as default in Settings for automatic use

### Access Control

- **System Manager:** Full access (all operations)
- **Custom Groups:** Define via security rules in `security/ir.model.access.csv`

## Dependencies

### Required
- Odoo 17+
- Base module
- Mail module
- Web module

### Optional
- `openpyxl` - For Excel/XLSX export
- `google-genai` - For Google Gemini
- `openai` - For OpenAI
- `anthropic` - For Claude
- `mistralai` - For Mistral

Install all with:
```bash
pip install -r requirements.txt
```

## Architecture

### Models

- **audit.report** - Main report storage
- **audit.ai.config** - AI provider configuration
- **ai.provider** - AI service definitions
- **ai.model** - AI model specifications
- **ai.log** - Operation and error logging
- **audit.report.wizard** - Report generation wizard

### Key Components

- `models/audit_report.py` - Report generation and export logic
- `models/ai_service.py` - AI provider implementations
- `models/ai_integration.py` - AI integration and prompting
- `models/ai_log.py` - Logging model
- `tools/logging_utils.py` - Logging utilities
- `tools/error_handler.py` - Error handling utilities
- `wizards/generate_report.py` - Report generation wizard

### Assets

- `static/src/js/access_matrix.js` - Access matrix renderer (legacy)
- `static/src/js/chatter_activity.js` - Chatter activity renderer (legacy)
- `static/description/icon.svg` - Module icon

*Note: Modern implementation uses server-side HTML rendering via computed fields.*

## Logging

Access logs via **Audit Agent → AI Service Logs**

Includes:
- Operation type and duration
- AI API calls and responses
- Error details with categorization
- User notifications on failures

## Development

### Running Tests

```bash
python -m pytest tests/
```

### Code Structure

```
audit_report_agent/
├── models/           # ORM models
├── views/            # Form/List views
├── wizards/          # Wizards
├── security/         # ACLs and groups
├── tools/            # Utilities
├── static/           # Assets and icon
├── data/             # Data files
├── tests/            # Test cases
└── __manifest__.py   # Module definition
```

## Troubleshooting

### Excel export returns CSV

**Cause:** openpyxl not installed
**Fix:**
```bash
pip install openpyxl
# Restart Odoo service
```

### AI insights not generating

**Cause:** No AI provider configured
**Fix:**
1. Go to Audit Agent → Settings
2. Configure an AI Provider
3. Ensure API credentials are valid

### Reports show no data

**Cause:** Module not upgraded
**Fix:**
1. Apps → Update Apps List
2. Find "Audit Report Agent" and click Upgrade
3. Hard-refresh browser (Ctrl+F5)

### ACL errors

**Cause:** User lacks permissions
**Fix:**
1. Go to Settings → Users
2. Add user to "Audit Report User" group or "System Manager"

## Security Notes

- All operations are logged for audit trails
- Access control enforced at model level
- PII can be redacted before external AI processing
- Error messages logged but don't expose sensitive data
- Email distribution supports encrypted attachments

## Performance

Typical operation times:
- Report generation: 1-10 seconds
- AI analysis: 5-30 seconds (depends on AI service)
- CSV export: < 1 second
- Excel export: 1-5 seconds

## Future Enhancements

- Scheduled report generation via cron
- Report distribution automation
- Custom report templates
- Multi-language support
- Advanced filtering and search
- Report archival and retention policies

## License

Proprietary - Gasine Mwangi

## Support

For issues or feature requests, contact the module author.

---

**Version:** 0.1.0  
**Author:** Gasine Mwangi  
**Last Updated:** December 2025

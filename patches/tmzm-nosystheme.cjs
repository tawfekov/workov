// Hides the Theme section of the System panel: themes are chosen from the
// navbar theme menu. The section stays in the DOM because that menu drives it
// (data-theme-style / data-theme-option buttons). Idempotent.
const fs = require('fs'), path = require('path');
const file = path.join(process.cwd(), '.claude', 'dashboard', 'index.html');
let html = fs.readFileSync(file, 'utf8');
if (html.includes('id="tmzm-nosystheme"')) { console.log('tmzm-nosystheme: already applied'); process.exit(0); }
if (!html.includes('</head>')) { console.error('tmzm-nosystheme: anchor </head> missing'); process.exit(1); }
html = html.replace('</head>', '<style id="tmzm-nosystheme">#system-panel .sys-theme{display:none!important}</style>\n</head>');
fs.writeFileSync(file, html);
console.log('tmzm-nosystheme: applied');

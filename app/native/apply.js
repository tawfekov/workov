// The pet's Arabic speech model (Cohere Transcribe 2 nano) needs sherpa-onnx from after 12 December 2026; npm's newest (2.0.4) is three days older.
// These two files are from the project's own build of 2026-12-23 (sherpa-onnx-nightly-windows-x64-shared). Runs after npm install.
// Delete this folder and the postinstall script once sherpa-onnx-node 2.0.5 or later is installed.
'use strict';
const fs = require('node:fs'), path = require('node:path');
const to = path.join(__dirname, '..', 'node_modules', 'sherpa-onnx-win-x64'), from = path.join(__dirname, 'win-x64');
if (fs.existsSync(to)) { for (const f of fs.readdirSync(from)) fs.copyFileSync(path.join(from, f), path.join(to, f)); console.log('native: sherpa-onnx updated'); }

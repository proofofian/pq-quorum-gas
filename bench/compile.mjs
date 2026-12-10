// Compile the benchmark contracts and the pinned ZKNOX Falcon verifier with
// solc 0.8.25 (the version and settings ETHFALCON's main branch uses), and
// write the ABI and bytecode to build/contracts.json.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import solc from "solc";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const remap = [
  ["ETHFALCON/", "lib/ETHFALCON/src/"],
  ["InterfaceVerifier/", "lib/ETHFALCON/lib/InterfaceVerifier/src/"],
  ["sstore2/", "lib/ETHFALCON/lib/sstore2/contracts/"],
];

function resolve(p) {
  for (const [from, to] of remap) if (p.startsWith(from)) return path.join(root, to, p.slice(from.length));
  return path.join(root, p);
}

function findImports(p) {
  const file = resolve(p);
  if (!fs.existsSync(file)) return { error: `not found: ${p}` };
  return { contents: fs.readFileSync(file, "utf8") };
}

const input = {
  language: "Solidity",
  sources: {
    "src/Quorum.sol": { content: fs.readFileSync(path.join(root, "src/Quorum.sol"), "utf8") },
    "src/Deps.sol": { content: fs.readFileSync(path.join(root, "src/Deps.sol"), "utf8") },
  },
  settings: {
    optimizer: { enabled: true, runs: 10000 },
    evmVersion: "cancun",
    outputSelection: { "*": { "*": ["abi", "evm.bytecode.object"] } },
  },
};

const out = JSON.parse(solc.compile(JSON.stringify(input), { import: findImports }));
const errors = (out.errors || []).filter((e) => e.severity === "error");
if (errors.length) {
  for (const e of errors) console.error(e.formattedMessage);
  process.exit(1);
}
const want = {
  EcdsaQuorum: "src/Quorum.sol",
  Erc7913Quorum: "src/Quorum.sol",
  ZKNOX_ethfalcon: "ETHFALCON/ZKNOX_ethfalcon.sol",
};
const result = { compiler: solc.version(), contracts: {} };
for (const [name, file] of Object.entries(want)) {
  const c = out.contracts[file]?.[name];
  if (!c) throw new Error(`missing ${name} in ${file}`);
  result.contracts[name] = { abi: c.abi, bytecode: "0x" + c.evm.bytecode.object };
}
fs.mkdirSync(path.join(root, "build"), { recursive: true });
fs.writeFileSync(path.join(root, "build/contracts.json"), JSON.stringify(result));
for (const [n, c] of Object.entries(result.contracts)) console.log(`${n}: ${(c.bytecode.length - 2) / 2} bytes`);

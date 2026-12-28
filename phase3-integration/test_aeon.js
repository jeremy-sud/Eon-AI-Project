/**
 * Mathematical and regression test suite for AeonJS (phase3-integration/aeon.js)
 */
const assert = require("assert");
const { AeonCore } = require("./aeon.js");

function testPadeTanh() {
  const core = new AeonCore({ reservoirSize: 16, seed: 42 });
  let prev = -2.0;
  for (let i = -400; i <= 400; i += 5) {
    const x = i / 100.0;
    const y = core._tanh(x);
    const yTrue = Math.tanh(x);
    assert(y >= -1.0 && y <= 1.0, `tanh out of bounds at x=${x}: ${y}`);
    assert(y >= prev - 1e-12, `tanh non-monotonic at x=${x}`);
    assert(Math.abs(y - yTrue) < 0.002, `tanh error too high at x=${x}: ${Math.abs(y - yTrue)}`);
    prev = y;
  }
}

function testSpectralRadiusCalibration() {
  const core = new AeonCore({ reservoirSize: 32, spectralRadius: 0.9, seed: 42 });
  const rho = core.computeSpectralRadius();
  assert(rho > 0.85 && rho < 0.95, `Unexpected spectral radius: ${rho}`);
}

function testCholeskyTrainingAndOnlineNLMS() {
  const N = 250;
  const inputs = Array.from({ length: N }, (_, i) => Math.sin(i * 0.1));
  const targets = Array.from({ length: N }, (_, i) => Math.sin((i + 1) * 0.1));

  const core = new AeonCore({ reservoirSize: 32, spectralRadius: 0.9, leakRate: 0.8, seed: 42 });
  const mse = core.train(inputs, targets, 50);
  assert(Number.isFinite(mse) && mse < 0.01, `Cholesky training MSE too high: ${mse}`);
  assert(core.checkStability(), "Core should be stable after training");

  // Verify NLMS online step reduces error on a constant target
  core.reset();
  core.update([0.5]);
  const e0 = core.onlineTrainStep(0.75, 0.2);
  let eLast = e0;
  for (let k = 0; k < 20; k++) {
    eLast = core.onlineTrainStep(0.75, 0.2);
  }
  assert(eLast < e0, `NLMS failed to reduce error: ${e0} -> ${eLast}`);
}

function testSerialization() {
  const core = new AeonCore({ reservoirSize: 16, seed: 123 });
  const snap = core.toJSON();
  const restored = AeonCore.fromJSON(snap);
  assert.strictEqual(restored.birthHash, core.birthHash);
  assert.strictEqual(restored.reservoirSeed, core.reservoirSeed);
}

testPadeTanh();
testSpectralRadiusCalibration();
testCholeskyTrainingAndOnlineNLMS();
testSerialization();
console.log("All AeonJS mathematical tests passed.");

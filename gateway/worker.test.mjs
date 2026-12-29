// node --test gateway/  — ตรวจการอนุญาตโดยไม่ต้องต่อ GitHub
import test from "node:test";
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {authorize} from "./worker.js";

const h = s => createHash("sha256").update(s).digest("hex");
const env = {TOKENS: JSON.stringify({
  [h("good")]: {app: "heatsafe", scopes: ["v2/hii/"], expires: "2999-01-01"},
  [h("old")]: {app: "x", scopes: ["v2/"], expires: "2000-01-01"}})};
const req = t => new Request("https://x/", {headers: t ? {authorization: "Bearer " + t} : {}});

test("authorize", async () => {
  assert.equal((await authorize(req(), env, "v2/hii/a.csv")).status, 401);
  assert.equal((await authorize(req("bad"), env, "v2/hii/a.csv")).status, 401);
  assert.equal((await authorize(req("old"), env, "v2/hii/a.csv")).status, 401);
  assert.equal((await authorize(req("good"), env, "v2/other/a.csv")).status, 403);
  assert.deepEqual(await authorize(req("good"), env, "v2/hii/a.csv"), {app: "heatsafe"});
});

// The user table's course filter and CSV (static/js/user-table.js, templates/u2table.html).
// Run: node --test scripts/verify/user_table.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const file = (path) => readFileSync(new URL(`../../${path}`, import.meta.url), "utf8");
new Function(file("static/js/user-table.js"))();
const { allCourses, matchesCourse, csvCell, usersCsv } = globalThis.UserTable;
const page = file("templates/u2table.html");

const row = (courses, cells = []) => ({
    dataset: { courses: JSON.stringify(courses) }, cells: cells.map((textContent) => ({ textContent })) });

test("the course list has each course once, and a course matches whole names only", () => {
    assert.deepEqual(allCourses([row(["CSP", "CSA"]), row([]), row(["CSA"])]), ["CSA", "CSP"]);
    assert.equal(matchesCourse(row(["CSSE"]), "CS"), false);
    assert.equal(matchesCourse(row(["CSA", "CSP"]), "CSP"), true);
    assert.equal(matchesCourse(row([]), "none"), true);
    assert.equal(matchesCourse(row(["CSA"]), "none"), false);
    assert.equal(matchesCourse(row([]), ""), true);
});

test("the CSV has the account columns, on one line each", () => {
    const cells = ["7", "ana", "Ana, B", "ana@example.com", "User", "\n   Active\n ", "", "\n CSA,\n   CSP \n", "Loading...", "Edit"];
    assert.equal(usersCsv([row(["CSA", "CSP"], cells)]),
        '"ID","UID","Name","Email","Role","Status","Courses"\r\n"7","ana","Ana, B","ana@example.com","User","Active","CSA, CSP"\r\n');
});

test("a name can't run as a formula", () => {
    for (const start of ["=", "+", "-", "@", "\t", "\r", "\n", "\uff1d", "\uff0b", "\uff0d", "\uff20", "  =", "\u00a0@"]) {
        assert.equal(csvCell(`${start}1`), `"'${start}1"`);
    }
    assert.equal(csvCell("x;=1+1"), '"x;=1+1"');
    assert.equal(csvCell(" Ana"), '" Ana"');
    assert.equal(csvCell('say "hi"'), '"say ""hi"""');
});

test("the CSV's columns are the table's", () => {
    const headings = [...page.matchAll(/<th>([^<]+)<\/th>/g)].map((match) => match[1]);
    const cells = headings.map((heading) => heading);
    const [first, second] = usersCsv([row([], cells)]).split("\r\n");
    assert.equal(first, second);
});

test("the page's own script is valid once Jinja is taken out", () => {
    const script = page.match(/<script>([\s\S]*?)<\/script>/)[1];
    assert.doesNotThrow(() => new Function(script.replace(/\{%[\s\S]*?%\}|\{\{[\s\S]*?\}\}/g, "")));
});

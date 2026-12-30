// The user table's course filter and CSV download (templates/u2table.html).
(function (root) {
    const HEADINGS = ["ID", "UID", "Name", "Email", "Role", "Status", "Courses"];
    const COLUMNS = [0, 1, 2, 3, 4, 5, 7]; // the table's cells for those; the picture, commits and actions are left out

    /** A row's course abbreviations, from its data-courses list. */
    function coursesOf(row) {
        return JSON.parse(row.dataset.courses || "[]");
    }

    /** Every course in the rows, once each, in order. */
    function allCourses(rows) {
        return [...new Set(rows.flatMap(coursesOf))].sort();
    }

    /** course is an abbreviation, "" for any, or "none" for accounts in no course. */
    function matchesCourse(row, course) {
        const courses = coursesOf(row);
        return course === "" || (course === "none" ? courses.length === 0 : courses.includes(course));
    }

    // The start of a formula, even after spaces; \uff1d and the rest are the full-width = + - @
    const FORMULA = /^[\t\r\n]|^\s*[=+\-@\uff1d\uff0b\uff0d\uff20]/;

    /**
     * One CSV cell. Names are typed by users, so text a spreadsheet would run as a formula gets a leading '.
     * Every cell is quoted: a spreadsheet whose separator is ; would split an unquoted "x;=1+1".
     */
    function csvCell(text) {
        return `"${(FORMULA.test(text) ? `'${text}` : text).replace(/"/g, '""')}"`;
    }

    function usersCsv(rows) {
        const lines = rows.map(row => COLUMNS.map(column => row.cells[column].textContent.replace(/\s+/g, " ").trim()));
        return [HEADINGS, ...lines].map(line => line.map(csvCell).join(",")).join("\r\n") + "\r\n";
    }

    function download(csv, fileName) {
        // The byte order mark makes Excel read accented names correctly
        const url = URL.createObjectURL(new Blob(["\ufeff", csv], { type: "text/csv;charset=utf-8" }));
        const link = document.createElement("a");
        link.href = url;
        link.download = fileName;
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(url);
    }

    root.UserTable = { allCourses, matchesCourse, csvCell, usersCsv, download };
})(globalThis);

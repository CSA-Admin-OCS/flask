"""Samples for flask.yml. Lines after "ruleid" must be flagged, lines after "ok" must not. Never run."""
import csv
import os
import subprocess

from flask import g, render_template, render_template_string, request
from markupsafe import Markup
from werkzeug.utils import secure_filename


class Accounts:
    @token_required()
    def put(self):
        body = request.get_json()
        # ruleid: flask-role-from-request
        g.current_user.role = body.get("role")

    @auth_required(["Admin"])
    def patch(self):
        body = request.get_json()
        # ok: flask-role-from-request
        User.find(body["id"]).role = body.get("role")

    @token_required()
    def delete(self):
        body = request.get_json()
        # ruleid: flask-account-from-request
        User.find(body.get("uid")).delete()

    @token_required()
    def get(self):
        # ruleid: flask-account-from-request
        return User.find(request.args["user_id"]).read()

    @token_required()
    def post(self):
        user = g.current_user
        body = request.get_json()
        # ok: flask-account-from-request
        uid = body.get("uid")
        if user.uid != uid and not user.is_admin():
            return {"message": "Forbidden"}, 403


def files(user, upload):
    # ruleid: flask-path-from-request
    folder = os.path.join("uploads", user.uid)
    # ruleid: flask-path-from-request
    send_file("uploads/" + request.args["file"])
    # ok: flask-path-from-request
    os.path.join("uploads", secure_filename(upload.filename))
    # ok: flask-path-from-request
    os.path.join("uploads", "default.png")
    return folder


def run(code):
    # ruleid: flask-starts-a-program
    subprocess.run(["python3", "-c", code], timeout=5)
    # ok: flask-starts-a-program
    subprocess.run(["git", "status"], check=True)
    # ok: flask-starts-a-program
    requests.post(RUNNER, json={"code": code}, timeout=5)


def pages(post):
    # ruleid: flask-unescaped-template
    Markup("<b>" + post.title + "</b>")
    # ruleid: flask-unescaped-template
    render_template_string("<b>" + post.title + "</b>")
    # ok: flask-unescaped-template
    render_template("post.html", post=post)


def export(out, users):
    writer = csv.writer(out)
    # ok: flask-csv-raw-text
    writer.writerow(["Name", "UID"])
    for user in users:
        # ruleid: flask-csv-raw-text
        writer.writerow([user.name, user.uid])
        # ok: flask-csv-raw-text
        writer.writerow([csv_cell(user.name), csv_cell(user.uid)])

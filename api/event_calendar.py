"""GET /api/event/calendar.ics: the public events as a calendar feed, or one event with ?id=.

A calendar app reads the feed again on its own, with no login, so it only ever holds what anyone can see. One event
follows the same rule as GET /api/event?id=: a draft reaches only its managers.
"""
from flask import Response, request

from api.event import EventResource, api, caller
from model.event import Event
from model.event_ics import calendar


class EventCalendar(EventResource):
    def get(self):
        if 'id' in request.args:
            events, name = [Event.find(request.args.get('id'), caller())], 'event.ics'
        else:
            events, name = Event.listing(), 'ocs-events.ics'
        return Response(calendar(events), content_type='text/calendar; charset=utf-8',
                        headers={'Content-Disposition': f'inline; filename="{name}"', 'Cache-Control': 'private, max-age=300'})


api.add_resource(EventCalendar, '/event/calendar.ics')

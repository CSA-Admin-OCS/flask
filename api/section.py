from flask import Blueprint, jsonify, current_app, Response, g
from flask_restful import Api, Resource # used for REST API building
from datetime import datetime
import jwt
from sqlalchemy.exc import IntegrityError
from __init__ import db
from api.authorize import token_required
from model import account_types
from model.user import Section
from api.request_body import json_object

section_api = Blueprint('section_api', __name__,
                   url_prefix='/api')

# API docs https://flask-restful.readthedocs.io/en/latest/api.html
api = Api(section_api)

class SectionAPI:        
         
    class _CRUD(Resource):  # Users API operation for Create, Read, Update, Delete 
        @token_required(account_types.admin_role())
        def post(self): # Create method
            ''' Read data for json body '''
            body = json_object()
            
            ''' Avoid garbage in, error checking '''
            # validate section name
            name = body.get('name')
            if name is None or len(name) < 2:
                return {'message': f'Name is missing, or is less than 2 characters'}, 400
            # validate abbreviation 
            abbreviation = body.get('abbreviation')
            if abbreviation is None or len(abbreviation) < 2:
                return {'message': f'Section abbreviation is missing, or is less than 2 characters'}, 400
            
            ''' #1: Setup SECTION OBJECT '''
            so = Section(name=name, 
                      abbreviation=abbreviation)
            
            ''' #2: Add SECTION to DATABASE '''
            # create user in database
            section = so.create()
            # success returns json of section 
            if section:
                return jsonify(section.read())
            # failure returns error
            return {'message': f'Processed {name}, either a format error or User ID {abbreviation} is duplicate'}, 400

        def get(self):
            sections = Section.query.all() # extract all sections from the database
             
            # prepare a json list of user dictionaries
            json_ready = [section.read() for section in sections]  
            
            # return response, a json list of user dictionaries
            return jsonify(json_ready)
        
        @token_required(account_types.admin_role())
        def put(self): # Update method: rename the section with this id
            body = json_object()
            section = Section.query.get(body.get('id')) if isinstance(body.get('id'), int) else None
            if section is None:
                return {'message': f"Section {body.get('id')} not found"}, 404
            name, abbreviation = body.get('name', section._name), body.get('abbreviation', section._abbreviation)
            if not all(isinstance(value, str) and len(value) >= 2 for value in (name, abbreviation)):
                return {'message': 'Name and abbreviation must be at least 2 characters'}, 400
            section._name, section._abbreviation = name, abbreviation
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                return {'message': f'Section {abbreviation} already exists'}, 409
            return jsonify(section.read())

        @token_required(account_types.admin_role())
        def delete(self): # Delete Method
            body = json_object()
            abbreviation = body.get('abbreviation')
            section = Section.query.filter_by(_abbreviation=abbreviation).first()
            if section is None:
                return {'message': f'Section {abbreviation} not found'}, 404
            section.delete()
            # 204 is the status code for delete with no json response
            return '', 204
         
    # building RESTapi endpoint
    api.add_resource(_CRUD, '/section')

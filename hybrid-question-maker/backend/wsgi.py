"""WSGI entry point.  Render:  gunicorn wsgi:app    PythonAnywhere: see deployment/pythonanywhere_wsgi.py"""
from hqm import create_app

app = create_app()

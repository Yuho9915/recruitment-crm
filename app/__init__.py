from flask import Flask, request

from .config import BACKUP_DIR, MAX_FILE_SIZE, UPLOAD_DIR
from .db import close_db, init_db
from .helpers import sync_recycle_pool
from .views_admin import admin_bp
from .views_auth import auth_bp
from .views_customer import customer_bp


def create_app():
    app = Flask(__name__)
    app.secret_key = 'crm-local-secret-key'
    app.config['MAX_CONTENT_LENGTH'] = MAX_FILE_SIZE
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    init_db()

    @app.before_request
    def before_request():
        if request.endpoint and request.endpoint != 'static' and not request.endpoint.startswith('auth.'):
            sync_recycle_pool()

    app.register_blueprint(auth_bp)
    app.register_blueprint(customer_bp)
    app.register_blueprint(admin_bp)
    app.teardown_appcontext(close_db)
    return app

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATABASE_PATH = BASE_DIR / 'database' / 'crm_db.db'
UPLOAD_DIR = BASE_DIR / 'uploads' / 'contracts'
BACKUP_DIR = BASE_DIR / 'backup'
MAX_FILE_SIZE = 20 * 1024 * 1024
ALLOWED_CHANNELS = ['小红书', '抖音']
STATUS_OPTIONS = ['待跟进', '沟通中', '高意向', '已成交', '已完成', '无意向/流失', '公海池待分配']
ROLES = {
    'admin': '管理员',
    'operation': '运营',
    'sales': '销售',
    'sales_leader': '销售组长',
}
CONTRACT_STATUSES = ['已签', '未签', '作废']
PER_PAGE = 10

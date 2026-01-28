import sqlite3
import os
import threading
from datetime import datetime
from PySide6.QtCore import QStandardPaths

class DatabaseManager:
    """Manages application data persistence using SQLite"""
    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        self.base_dir = self._get_base_dir()
        self.db_paths = {
            'logs': os.path.join(self.base_dir, 'data', 'logs.db'),
            'grades': os.path.join(self.base_dir, 'data', 'grades.db')
        }
        self.old_db_path = os.path.join(self.base_dir, 'data', 'app_data.db')
        self._init_db()
        self._migrate_if_needed()

    @classmethod
    def get_instance(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def _get_base_dir(self):
        """Standard path resolution inherited from logger logic"""
        base_dir = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
        if not base_dir or "VerificadorNotas" not in base_dir:
            generic_dir = QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation)
            if not generic_dir:
                base_dir = os.path.expanduser("~/.local/share/VerificadorNotas")
            else:
                base_dir = os.path.join(generic_dir, "VerificadorNotas")
        return base_dir

    def _init_db(self):
        """Initialize database schemas for both databases"""
        os.makedirs(os.path.join(self.base_dir, 'data'), exist_ok=True)
        
        # Initialize Logs Database
        with self._get_connection('logs') as conn:
            cursor = conn.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    level TEXT,
                    logger_name TEXT,
                    module TEXT,
                    func_name TEXT,
                    line_no INTEGER,
                    message TEXT,
                    exception TEXT
                )
            ''')
            conn.commit()

        # Initialize Grades Database
        with self._get_connection('grades') as conn:
            cursor = conn.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS courses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    moodle_id INTEGER UNIQUE,
                    name TEXT
                )
            ''')
            
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS grades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    course_id INTEGER,
                    item_id INTEGER,
                    assignment_name TEXT,
                    grade REAL,
                    max_grade REAL,
                    percentage TEXT,
                    grade_date TEXT,
                    last_updated TEXT,
                    UNIQUE(course_id, item_id),
                    FOREIGN KEY(course_id) REFERENCES courses(moodle_id)
                )
            ''')
            conn.commit()

    def _get_connection(self, db_type='grades'):
        """Get connection to specific database type ('logs' or 'grades')"""
        path = self.db_paths.get(db_type, self.db_paths['grades'])
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn

    def _migrate_if_needed(self):
        """Migrate data from old app_data.db if it exists"""
        if not os.path.exists(self.old_db_path):
            return

        print(f"Migrating data from {self.old_db_path}...")
        try:
            old_conn = sqlite3.connect(self.old_db_path)
            old_conn.row_factory = sqlite3.Row
            
            # Migrate Logs
            try:
                logs = old_conn.execute("SELECT * FROM logs").fetchall()
                if logs:
                    with self._get_connection('logs') as logs_conn:
                        logs_conn.executemany('''
                            INSERT INTO logs (timestamp, level, logger_name, module, func_name, line_no, message, exception)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ''', [(l['timestamp'], l['level'], l['logger_name'], l['module'], l['func_name'], l['line_no'], l['message'], l['exception']) for l in logs])
                        logs_conn.commit()
            except sqlite3.OperationalError:
                pass # Logs table might not exist

            # Migrate Courses
            try:
                courses = old_conn.execute("SELECT * FROM courses").fetchall()
                if courses:
                    with self._get_connection('grades') as grades_conn:
                        grades_conn.executemany('''
                            INSERT OR IGNORE INTO courses (moodle_id, name)
                            VALUES (?, ?)
                        ''', [(c['moodle_id'], c['name']) for c in courses])
                        grades_conn.commit()
            except sqlite3.OperationalError:
                pass

            # Migrate Grades
            try:
                grades = old_conn.execute("SELECT * FROM grades").fetchall()
                if grades:
                    with self._get_connection('grades') as grades_conn:
                        grades_conn.executemany('''
                            INSERT OR REPLACE INTO grades 
                            (course_id, item_id, assignment_name, grade, max_grade, percentage, grade_date, last_updated)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ''', [(g['course_id'], g['item_id'], g['assignment_name'], g['grade'], g['max_grade'], g['percentage'], g['grade_date'], g['last_updated']) for g in grades])
                        grades_conn.commit()
            except sqlite3.OperationalError:
                pass

            old_conn.close()
            
            # Archive old database
            backup_path = self.old_db_path + ".bak"
            if os.path.exists(backup_path):
                os.remove(backup_path)
            os.rename(self.old_db_path, backup_path)
            print(f"Migration successful. Old DB backed up to {backup_path}")
            
        except Exception as e:
            print(f"Error during migration: {e}")


    # --- Log Methods ---

    def add_log(self, record, message, exception=None):
        """Insert a log record into the database"""
        try:
            with self._get_connection('logs') as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO logs (timestamp, level, logger_name, module, func_name, line_no, message, exception)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ''', (
                    datetime.fromtimestamp(record.created).strftime('%Y-%m-%d %H:%M:%S'),
                    record.levelname,
                    record.name,
                    record.module,
                    record.funcName,
                    record.lineno,
                    message,
                    exception
                ))
                conn.commit()
                
                # Prune logs occasionally (e.g., every 50 logs)
                if record.relativeCreated % 50 < 1:
                    self.prune_logs()
        except Exception as e:
            print(f"Error writing to database: {e}")

    def prune_logs(self, limit=5000):
        """Keep only the latest logs"""
        try:
            with self._get_connection('logs') as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT ?)", (limit,))
                conn.commit()
        except Exception:
            pass

    def get_logs(self, limit=100, level=None, search=None):
        """Retrieve logs with optional filtering"""
        query = "SELECT * FROM logs WHERE 1=1"
        params = []
        
        if level:
            query += " AND level = ?"
            params.append(level)
        if search:
            query += " AND (message LIKE ? OR module LIKE ?)"
            params.extend([f"%{search}%", f"%{search}%"])
            
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        
        try:
            with self._get_connection('logs') as conn:
                cursor = conn.cursor()
                cursor.execute(query, params)
                return cursor.fetchall()
        except Exception as e:
            print(f"Error retrieving logs: {e}")
            return []

    # --- Grade Methods ---

    def save_grades(self, grades):
        """Save a list of GradeItem dictionaries to the database"""
        try:
            now = datetime.now().isoformat()
            with self._get_connection('grades') as conn:
                cursor = conn.cursor()
                
                for g in grades:
                    # Ensure course exists
                    cursor.execute('''
                        INSERT OR IGNORE INTO courses (moodle_id, name)
                        VALUES (?, ?)
                    ''', (g.get('course_id'), g.get('course_name')))
                    
                    # Insert or update grade
                    cursor.execute('''
                        INSERT OR REPLACE INTO grades 
                        (course_id, item_id, assignment_name, grade, max_grade, percentage, grade_date, last_updated)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (
                        g.get('course_id'),
                        g.get('item_id'),
                        g.get('assignment_name'),
                        g.get('grade'),
                        g.get('max_grade'),
                        g.get('percentage'),
                        g.get('grade_date'),
                        now
                    ))
                conn.commit()
        except Exception as e:
            print(f"Error saving grades to DB: {e}")

    def load_grades(self):
        """Load all grades from the database, joined with course names"""
        try:
            with self._get_connection('grades') as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT g.*, c.name as course_name 
                    FROM grades g
                    JOIN courses c ON g.course_id = c.moodle_id
                    ORDER BY c.name, g.assignment_name
                ''')
                return cursor.fetchall()
        except Exception as e:
            print(f"Error loading grades from DB: {e}")
            return []

    def clear_grades(self):
        """Clear all grade data"""
        try:
            with self._get_connection('grades') as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM grades")
                cursor.execute("DELETE FROM courses")
                conn.commit()
        except Exception as e:
            print(f"Error clearing grades from DB: {e}")

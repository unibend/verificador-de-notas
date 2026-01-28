import requests
import json
import os
from datetime import datetime
import platform
import sys
import subprocess
import time
import threading
from functools import lru_cache
import random
from PySide6.QtCore import QSettings, QObject, Signal
from PySide6.QtWidgets import QMessageBox
from .grade_model import GradeModel, GradeItem
from .unified_notifications import UnifiedNotificationManager
import keyring
from keyring.backends import fail
import logging
from .logger import get_logger, log_authentication_attempt, log_api_call, log_error_context

# Set up logger
logger = get_logger('grade_checker')

class RateLimiter:
    """Simple rate limiter for API calls"""

    def __init__(self, calls_per_minute=8):
        self.calls_per_minute = calls_per_minute
        self.call_times = []
        self.min_interval = 60.0 / calls_per_minute  # Minimum seconds between calls

    def can_make_call(self):
        """Check if we can make an API call without exceeding rate limit"""
        now = time.time()

        # Remove calls older than 1 minute
        self.call_times = [t for t in self.call_times if now - t < 60]

        # Check if we can make another call
        if len(self.call_times) < self.calls_per_minute:
            self.call_times.append(now)
            return True

        # Check if enough time has passed since the oldest call
        oldest_call = min(self.call_times)
        if now - oldest_call >= self.min_interval:
            self.call_times.append(now)
            return True

        return False

    def get_wait_time(self):
        """Get seconds to wait before next call"""
        if not self.call_times:
            return 0

        now = time.time()
        self.call_times = [t for t in self.call_times if now - t < 60]

        if len(self.call_times) < self.calls_per_minute:
            return 0

        oldest_call = min(self.call_times)
        wait_time = self.min_interval - (now - oldest_call)
        return max(0, wait_time)

class SecureStorage:
    """Cross-platform secure storage using keyring library
    
    Keyring automatically selects the best available backend for each platform:
    - Windows: Windows Credential Manager (WinVaultKeyring)
    - macOS: Keychain (Keychain)
    - Linux: Secret Service API (SecretService) or fallback options
    """
    
    def __init__(self):
        """Initialize secure storage with keyring"""
        # Verify keyring is properly configured
        try:
            current_backend = keyring.get_keyring()
            backend_name = current_backend.__class__.__name__
            backend_module = current_backend.__class__.__module__
            
            # Check if using a fail backend (which means no working backend)
            if isinstance(current_backend, fail.Keyring):
                print(f"Warning: No secure keyring backend available. Using: {backend_name}")
                print("Credentials will not be securely stored!")
            else:
                logger.info(f"Secure keyring backend in use: {backend_module}.{backend_name}")
        except Exception as e:
            log_error_context(e, "Checking keyring backend")
    
    def store_password(self, service, username, password):
        """Store password securely using keyring"""
        try:
            keyring.set_password(service, username, password)
            return True
        except Exception as e:
            log_error_context(e, f"Storing password for {username}")
            return False
    
    def get_password(self, service, username):
        """Retrieve password from secure storage"""
        try:
            return keyring.get_password(service, username)
        except Exception as e:
            log_error_context(e, f"Retrieving password for {username}")
            return None
    
    def delete_password(self, service, username):
        """Delete stored password from keyring"""
        try:
            keyring.delete_password(service, username)
            return True
        except Exception as e:
            log_error_context(e, f"Deleting password for {username}")
            return False

class MoodleGradeChecker(QObject):
    # Add signals for notifications to be handled by main thread
    notification_requested = Signal(str, str, dict)
    token_expired = Signal()
    
    def __init__(self):
        super().__init__()
        self.base_dir = self._get_base_dir()
        self.base_url = "https://www.uneti.edu.ve/campus/"
        self.api_url = f"{self.base_url}/webservice/rest/server.php"
        self.max_grade = 20
        
        # User-Agent spoofing (Samsung S23 Ultra)
        self.user_agent = "Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/116.0.0.0 Mobile Safari/537.36"
        
        # Initialize session
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': self.user_agent,
            'Accept': 'application/json, text/plain, */*',
            'Accept-Language': 'es-ES,es;q=0.9,en;q=0.8'
        })
        
        # Cache for User ID to avoid redundant calls
        self._cached_userid = None
        
        # Initialize secure storage
        self.secure_storage = SecureStorage()
        
        # Initialize grade model
        self.grade_model = GradeModel()
        
        # Initialize unified notification manager
        self.notification_manager = UnifiedNotificationManager()
        
        # Settings
        self.settings = QSettings("VerificadorNotas", "Settings")
        
        # Load previous grades from database
        self.grade_model.load_from_db()
        
        # Get stored token if available
        self.token = self.get_token_from_storage()

        # Initialize rate limiter for API calls
        self.rate_limiter = RateLimiter(calls_per_minute=8)  # Conservative rate limit

        # Connect the signal to the slot
        self.notification_requested.connect(self.handle_notification_request)

    def _get_base_dir(self):
        """Standard path resolution"""
        from PySide6.QtCore import QStandardPaths
        base_dir = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
        if not base_dir or "VerificadorNotas" not in base_dir:
            generic_dir = QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation)
            if not generic_dir:
                base_dir = os.path.expanduser("~/.local/share/VerificadorNotas")
            else:
                base_dir = os.path.join(generic_dir, "VerificadorNotas")
        return base_dir
    
    def check_internet_connectivity(self):
        """Check if we can reach the UNETI website"""
        try:
            response = requests.get(self.base_url, timeout=5, verify=True)
            return response.status_code == 200
        except:
            try:
                response = requests.get("https://www.google.com", timeout=5)
                return response.status_code == 200
            except:
                return False
    
    def backup_previous_grades(self):
        """Create a backup of the previous grades in settings"""
        try:
            # Save current grades as backup
            self.grade_model.save_to_db()
        except Exception as e:
            log_error_context(e, "Creating backup of grades")

    def format_timestamp(self, unix_timestamp):
        """Convert Unix timestamp to readable format"""
        try:
            return datetime.fromtimestamp(int(unix_timestamp)).strftime('%Y-%m-%d %H:%M:%S')
        except:
            return "Fecha desconocida"
    
    def save_detailed_history(self, grades_data, username):
        """Save detailed grade information to settings"""
        try:
            timestamp = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
            
            # Create history entry
            history_entry = {
                'timestamp': timestamp,
                'username': username,
                'courses': {}
            }
            
            for course_name, course_data in grades_data.items():
                history_entry['courses'][course_name] = {
                    'course_id': course_data['course_id'],
                    'total_assignments': len(course_data['grades']),
                    'graded_assignments': course_data['graded_assignments'],
                    'total_achieved': course_data['total_achieved'],
                    'total_possible': course_data['total_possible'],
                    'percentage': course_data['percentage'],
                    'grades': course_data['grades']
                }
            
            # Save to settings
            history_key = f"history/{timestamp}"
            self.settings.setValue(history_key, json.dumps(history_entry))
            
        except Exception as e:
            log_error_context(e, "Saving detailed history")
    
    def is_configured(self):
        """Check if the app is configured"""
        return bool(self.token)
    
    def has_stored_credentials(self):
        """Check if credentials are stored"""
        return bool(self.get_token_from_storage())
    
    def is_automation_enabled(self):
        """Check if automation is enabled"""
        return self.settings.value("automation/enabled", False, type=bool)
    
    def get_automation_interval(self):
        """Get automation interval in minutes"""
        return self.settings.value("automation/interval", 30, type=int)

    def get_token_from_storage(self):
        """Retrieve API token from secure storage"""
        try:
            username = self.settings.value("credentials/username")
            if username:
                return self.secure_storage.get_password("verificador-notas", username)
        except Exception as e:
            log_error_context(e, "Retrieving token from storage")
        return None

    def store_credentials(self, username, password):
        """Store user credentials securely"""
        try:
            # Get token from Moodle
            token = self.get_token(username, password)
            if token:
                # Store token in secure storage
                if self.secure_storage.store_password("verificador-notas", username, token):
                    self.settings.setValue("credentials/username", username)
                    self.token = token
                    return True
            return False
        except Exception as e:
            log_error_context(e, "Storing credentials")
            return False

    def get_token(self, username, password):
        """Get token from Moodle"""
        data = {
            'username': username,
            'password': password,
            'service': 'moodle_mobile_app'
        }
        
        try:
            response = requests.post(
                f"{self.base_url}/login/token.php",
                data=data,
                timeout=30,
                verify=True  # Ensure SSL verification
            )
            response.raise_for_status()
            result = response.json()
            
            if 'token' in result:
                return result['token']
            elif 'error' in result:
                print(f"Moodle API error: {result['error']}")
            return None
            
        except requests.exceptions.Timeout:
            log_api_call("get_token", success=False, error_message="Timeout connecting to UNETI server")
            return None
        except requests.exceptions.ConnectionError:
            log_api_call("get_token", success=False, error_message="Cannot connect to UNETI server")
            return None
        except requests.exceptions.HTTPError as e:
            log_api_call("get_token", success=False, error_message=str(e))
            return None
        except ValueError as e:
            log_api_call("get_token", success=False, error_message="JSON decode error")
            return None
        except Exception as e:
            log_error_context(e, "Unexpected error getting token")
            return None

    def clear_credentials(self):
        """Remove stored credentials"""
        try:
            username = self.settings.value("credentials/username")
            if username:
                self.secure_storage.delete_password("verificador-notas", username)
            self.settings.remove("credentials/username")
            self.token = None
        except:
            pass

    def enable_automation(self, interval):
        """Enable automated grade checking"""
        self.settings.setValue("automation/enabled", True)
        self.settings.setValue("automation/interval", interval)

    def disable_automation(self):
        """Disable automated grade checking"""
        self.settings.setValue("automation/enabled", False)

    def validate_token(self):
        """Validate that the token works and cache User ID"""
        if not self.token:
            return False
        try:
            # If we already have a cached userid, the token was likely valid recently,
            # but we still want one site_info call to be sure.
            user_info = self.get_user_info()
            if user_info and 'userid' in user_info:
                self._cached_userid = user_info['userid']
                return True
            return False
        except Exception as e:
            logger.error(f"Error validating token: {e}")
            return False

    def make_api_call(self, function, params=None):
        """Make a call to Moodle API with rate limiting and jitter"""
        if not self.token:
            logger.error("No API token available for API call")
            return None

        # Check rate limit before making the call
        if not self.rate_limiter.can_make_call():
            wait_time = self.rate_limiter.get_wait_time()
            if wait_time > 0:
                logger.debug(f"Rate limiting: waiting {wait_time:.1f} seconds before API call")
                # Ensure we only sleep if in a background thread
                if threading.current_thread() is threading.main_thread():
                    logger.warning("Rate limiting: main thread would block! Processing events instead.")
                    start_wait = time.time()
                    from PySide6.QtWidgets import QApplication
                    while time.time() - start_wait < wait_time:
                        QApplication.processEvents()
                        time.sleep(0.1)
                else:
                    time.sleep(wait_time)

        # Add a very small humanizing jitter (0.5 to 1.5 seconds)
        if threading.current_thread() is not threading.main_thread():
            jitter = random.uniform(0.5, 1.5)
            time.sleep(jitter)

        data = {
            'wstoken': self.token,
            'wsfunction': function,
            'moodlewsrestformat': 'json'
        }
        if params:
            data.update(params)

        try:
            start_time = time.time()
            # Use self.session instead of requests.post
            response = self.session.post(self.api_url, data=data, timeout=30, verify=True)
            response.raise_for_status()
            result = response.json()
            duration = time.time() - start_time

            if isinstance(result, dict) and 'exception' in result:
                error_msg = result.get('message', 'Unknown error')
                error_code = result.get('errorcode', '')
                
                # Check for token expiry
                if error_code == 'invalidtoken' or 'token' in error_msg.lower():
                    logger.warning("Moodle session/token expired")
                    self.token_expired.emit()
                    self._cached_userid = None # Clear cache
                
                log_api_call(function, success=False, response_time=duration, error_message=error_msg)
                return None

            log_api_call(function, success=True, response_time=duration)
            return result
        except Exception as e:
            log_api_call(function, success=False, error_message=str(e))
            return None

    def get_user_info(self):
        """Get current user information with simple caching of the common response"""
        # We don't cache the whole site_info call because it's often used for validation,
        # but we do use it to populate self._cached_userid.
        result = self.make_api_call('core_webservice_get_site_info')
        if result and 'userid' in result:
            self._cached_userid = result['userid']
        return result

    def get_enrolled_courses(self):
        """Get courses the user is enrolled in using cached User ID"""
        userid = self._cached_userid
        if not userid:
            user_info = self.get_user_info()
            if not user_info or 'userid' not in user_info:
                return None
            userid = user_info['userid']
        
        return self.make_api_call('core_enrol_get_users_courses', 
                                {'userid': userid})

    def get_grades_for_course(self, course_id):
        """Get grades for a specific course using cached User ID"""
        userid = self._cached_userid
        if not userid:
            user_info = self.get_user_info()
            if not user_info or 'userid' not in user_info:
                return None
            userid = user_info['userid']
        
        return self.make_api_call('gradereport_user_get_grade_items',
                                {'courseid': course_id, 'userid': userid})

    def handle_notification_request(self, title, message, grade_details):
        """Handle notification requests in the main thread"""
        try:
            # Use unified notification manager
            if grade_details:
                course_name = grade_details.get('course', 'Curso Desconocido')
                assignment_name = grade_details.get('assignment', 'Tarea Desconocida')
                new_grade = grade_details.get('new_grade', 'Desconocido')
                old_grade = grade_details.get('old_grade', None)
                
                self.notification_manager.show_grade_change_notification(
                    course_name, assignment_name, old_grade, new_grade
                )
            else:
                self.notification_manager.show_notification(title, message)
        except Exception as e:
            print(f"Error handling notification: {e}")

    def send_notification(self, title, message, grade_details=None):
        """Send a desktop notification via signal"""
        # Emit signal instead of directly showing GUI
        self.notification_requested.emit(title, message, grade_details or {})

    def extract_grade_items(self, grades_data):
        """Extract individual grade items from the nested structure"""
        grade_items = []
        
        if not grades_data or 'usergrades' not in grades_data:
            return grade_items
        
        for user_grade in grades_data['usergrades']:
            if 'gradeitems' in user_grade:
                for item in user_grade['gradeitems']:
                    item_name = item.get('itemname')
                    
                    if not item_name or item_name.lower() in ['none', 'null', '']:
                        continue
                    
                    grade_item = {
                        'id': item.get('id'),
                        'itemname': item_name,
                        'graderaw': item.get('graderaw'),
                        'gradeformatted': item.get('gradeformatted', 'Sin calificación'),
                        'grademax': item.get('grademax'),
                        'grademin': item.get('grademin'),
                        'percentageformatted': item.get('percentageformatted', 'N/A'),
                        'gradedategraded': item.get('gradedategraded')
                    }
                    grade_items.append(grade_item)
        
        return grade_items

    def get_all_grades(self):
        """Get all grades from all enrolled courses"""
        courses = self.get_enrolled_courses()
        if not courses:
            return None

        logger.info(f"Found {len(courses)} enrolled courses. Fetching grades...")
        all_grades = {}
        
        for course in courses:
            course_id = course['id']
            course_name = course['fullname']
            
            logger.debug(f"Processing course: {course_name} (ID: {course_id})")
            grades_data = self.get_grades_for_course(course_id)
            grade_items = self.extract_grade_items(grades_data)
            
            if grade_items:
                logger.debug(f"Extracted {len(grade_items)} grade items for {course_name}")
                percentage, achieved, possible, graded_count = self.calculate_course_percentage(grade_items)
                
                all_grades[course_name] = {
                    'course_id': course_id,
                    'grades': grade_items,
                    'percentage': percentage,
                    'total_achieved': achieved,
                    'total_possible': possible,
                    'graded_assignments': graded_count
                }
        
        return all_grades

    def calculate_course_percentage(self, grade_items):
        """Calculate the percentage of maximum course grade achieved"""
        total_achieved = 0
        graded_count = 0
        
        for item in grade_items:
            if item.get('graderaw') is not None:
                graded_count += 1
                total_achieved += item.get('graderaw', 0)
        
        if graded_count == 0:
            return 0, 0, self.max_grade, 0
        
        percentage = (total_achieved / self.max_grade) * 100
        percentage = min(percentage, 100)
        
        return percentage, total_achieved, self.max_grade, graded_count

    def load_previous_grades(self):
        """Load previously saved grades from model"""
        return self.grade_model.get_grades()

    def save_current_grades(self, grades_data):
        """Save current grades to model and settings"""
        try:
            # Convert grades data to GradeItem objects
            new_grades = []
            for course_name, course_data in grades_data.items():
                for grade_item in course_data.get('grades', []):
                    grade_obj = GradeItem(
                        course_name=course_name,
                        assignment_name=grade_item.get('itemname', ''),
                        grade=grade_item.get('graderaw'),
                        max_grade=grade_item.get('grademax'),
                        percentage=grade_item.get('percentageformatted', ''),
                        grade_date=self.format_timestamp(grade_item.get('gradedategraded', '')) if grade_item.get('gradedategraded') else '',
                        course_id=course_data.get('course_id'),
                        item_id=grade_item.get('id')
                    )
                    new_grades.append(grade_obj)
            
            # Update the model and DB
            self.grade_model.update_grades(new_grades)
            self.grade_model.save_to_db()
            
        except Exception as e:
            print(f"Error saving current grades: {e}")

    def get_current_grades_display(self):
        """Get formatted string of current grades from model"""
        if not self.is_configured():
            return "No hay calificaciones disponibles.\nPor favor, configure sus credenciales primero."
        
        if not self.grade_model.get_grades():
            return "No hay calificaciones disponibles aún.\nUse el botón 'Verificar Notas' para obtener sus calificaciones."
        
        # Format grades for display
        display_text = f"Calificaciones Actuales - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        display_text += "=" * 60 + "\n\n"
        
        # Group by course
        courses = {}
        for grade in self.grade_model.get_grades():
            if grade.course_name not in courses:
                courses[grade.course_name] = []
            courses[grade.course_name].append(grade)
        
        for course_name, course_grades in courses.items():
            summary = self.grade_model.get_course_summary(course_name)
            if summary:
                display_text += f"📚 Curso: {course_name}\n"
                display_text += f"    Calificación: {summary['total_achieved']:.2f}/{summary['total_possible']} ({summary['percentage']:.2f}%)\n"
                display_text += f"    Tareas Calificadas: {summary['graded_assignments']}/{summary['total_assignments']}\n\n"
        
        return display_text

    def init_history(self):
        """Initialize the history in settings if it doesn't exist"""
        if not self.settings.contains("history/initialized"):
            self.settings.setValue("history/initialized", True)
            self.settings.setValue("history/start_date", datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            self.settings.setValue("history/max_grade", self.max_grade)

    def log_to_history(self, message, course_name=None, grade_item=None, old_grade=None, new_grade=None):
        """Log a message to the history in settings"""
        self.init_history()
        
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        
        # Create log entry
        log_entry = {
            'timestamp': timestamp,
            'message': message,
            'course_name': course_name,
            'grade_item': grade_item,
            'old_grade': old_grade,
            'new_grade': new_grade
        }
        
        # Save to settings
        log_key = f"history/logs/{timestamp}"
        self.settings.setValue(log_key, json.dumps(log_entry))

    def compare_grades(self, current_grades_data, previous_grades):
        """Compare current grades with previous grades and log changes"""
        changes = []
        notification_messages = []
        
        # Get username from settings
        username = self.settings.value("credentials/username", "Usuario Desconocido")
        
        # Save current state to detailed history
        self.save_detailed_history(current_grades_data, username)
        
        if not previous_grades:
            # First run - log all courses
            self.log_to_history("PRIMERA EJECUCIÓN - Estableciendo calificaciones base")
            for course_name, course_data in current_grades_data.items():
                graded_count = course_data.get('graded_assignments', 0)
                percentage = course_data.get('percentage', 0)
                achieved = course_data.get('total_achieved', 0)
                
                if graded_count > 0:
                    changes.append(f"Línea base establecida para {course_name} ({achieved:.2f}/{self.max_grade}, {percentage:.2f}%)")
                else:
                    changes.append(f"Línea base establecida para {course_name} (sin calificaciones aún)")
        
            return changes, notification_messages
    
        # Before comparing, backup the previous grades
        self.backup_previous_grades()
        
        # Convert current grades data to GradeItem objects for comparison
        current_grades = []
        for course_name, course_data in current_grades_data.items():
            for grade_item in course_data.get('grades', []):
                grade_obj = GradeItem(
                    course_name=course_name,
                    assignment_name=grade_item.get('itemname', ''),
                    grade=grade_item.get('graderaw'),
                    max_grade=grade_item.get('grademax'),
                    percentage=grade_item.get('percentageformatted', ''),
                    grade_date=self.format_timestamp(grade_item.get('gradedategraded', '')) if grade_item.get('gradedategraded') else '',
                    course_id=course_data.get('course_id'),
                    item_id=grade_item.get('id')
                )
                current_grades.append(grade_obj)
        
        # Use model's comparison method
        changes, detailed_results = self.grade_model.compare_with_previous(current_grades, previous_grades)
        
        # Send notifications for each specific change type
        # 1. New Courses
        for course in detailed_results.get('added_courses', []):
            self.notification_manager.show_course_added_notification(course)
            
        # 2. Removed Courses
        for course in detailed_results.get('removed_courses', []):
            self.notification_manager.show_course_removed_notification(course)
            
        # 3. Grade Updates
        for update in detailed_results.get('grade_updates', []):
            self.notification_manager.show_grade_change_notification(
                update['course'], update['assignment'], update['old_grade'], update['new_grade']
            )
            
        # 4. New Grades
        for new in detailed_results.get('new_grades', []):
            self.notification_manager.show_grade_change_notification(
                new['course'], new['assignment'], None, new['grade']
            )
            
        # 5. Deadline Updates
        for deadline in detailed_results.get('deadline_updates', []):
            self.notification_manager.show_deadline_updated_notification(
                deadline['course'], deadline['assignment'], deadline['new_date']
            )
        
        return changes, notification_messages

    def check_grades(self):
        """Check for grade changes and return list of changes"""
        if not self.check_internet_connectivity():
            return ["❌ Error: No hay conexión a internet o el sitio de UNETI no está disponible"]
            
        if not self.validate_token():
            return ["❌ Error: Token inválido o faltante"]
        
        try:
            current_grades_data = self.get_all_grades()
            if not current_grades_data:
                return ["❌ Error al recuperar calificaciones"]
            
            # Get previous grades from model
            previous_grades = self.load_previous_grades()
            changes, _ = self.compare_grades(current_grades_data, previous_grades)
            
            # Save current grades to model
            self.save_current_grades(current_grades_data)
            
            return changes if changes else []
            
        except Exception as e:
            return [f"❌ Error: {str(e)}"]

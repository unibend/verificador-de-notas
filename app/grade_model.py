from PySide6.QtCore import QAbstractTableModel, Qt, QModelIndex, Signal
from PySide6.QtGui import QColor
from datetime import datetime
import json
from .database_manager import DatabaseManager
from .logger import get_logger, log_error_context

logger = get_logger('grade_model')

class GradeItem:
    """Represents a single grade item"""
    def __init__(self, course_name="", assignment_name="", grade=None, max_grade=None, 
                 percentage="", grade_date="", course_id=None, item_id=None):
        self.course_name = course_name
        self.assignment_name = assignment_name
        self.grade = grade
        self.max_grade = max_grade
        self.percentage = percentage
        self.grade_date = grade_date
        self.course_id = course_id
        self.item_id = item_id
    
    def to_dict(self):
        """Convert to dictionary for storage"""
        return {
            'course_name': self.course_name,
            'assignment_name': self.assignment_name,
            'grade': self.grade,
            'max_grade': self.max_grade,
            'percentage': self.percentage,
            'grade_date': self.grade_date,
            'course_id': self.course_id,
            'item_id': self.item_id
        }
    
    @classmethod
    def from_dict(cls, data):
        """Create from dictionary"""
        return cls(
            course_name=data.get('course_name', ''),
            assignment_name=data.get('assignment_name', ''),
            grade=data.get('grade'),
            max_grade=data.get('max_grade'),
            percentage=data.get('percentage', ''),
            grade_date=data.get('grade_date', ''),
            course_id=data.get('course_id'),
            item_id=data.get('item_id')
        )

class GradeModel(QAbstractTableModel):
    """Qt model for storing and displaying grades"""
    
    # Signals
    data_changed = Signal(list)  # Emitted when grades change
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.grades = []
        self.headers = ["Curso", "Tarea", "Calificación", "Máximo", "Porcentaje", "Fecha"]
        
    def rowCount(self, parent=QModelIndex()):
        return len(self.grades)
    
    def columnCount(self, parent=QModelIndex()):
        return len(self.headers)
    
    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headers[section]
        return None
    
    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.grades):
            return None
        
        grade_item = self.grades[index.row()]
        
        if role == Qt.DisplayRole:
            if index.column() == 0:
                return grade_item.course_name
            elif index.column() == 1:
                return grade_item.assignment_name
            elif index.column() == 2:
                return str(grade_item.grade) if grade_item.grade is not None else "Sin calificar"
            elif index.column() == 3:
                return str(grade_item.max_grade) if grade_item.max_grade is not None else ""
            elif index.column() == 4:
                return grade_item.percentage
            elif index.column() == 5:
                return grade_item.grade_date
        
        elif role == Qt.TextAlignmentRole:
            if index.column() in [2, 3, 4]:  # Numeric columns
                return Qt.AlignCenter
            return Qt.AlignLeft
        
        elif role == Qt.BackgroundRole:
            # Color coding based on grade status
            if grade_item.grade is not None:
                if grade_item.grade >= 18:  # Excellent
                    return QColor(200, 255, 200)  # Light green
                elif grade_item.grade >= 16:  # Good
                    return QColor(255, 255, 200)  # Light yellow
                elif grade_item.grade >= 12:  # Pass
                    return QColor(255, 220, 200)  # Light orange
                else:  # Fail
                    return QColor(255, 200, 200)  # Light red
            else:
                return QColor(240, 240, 240)  # Light gray for ungraded
        
        return None
    
    def setData(self, index, value, role=Qt.EditRole):
        if not index.isValid() or index.row() >= len(self.grades):
            return False
        
        grade_item = self.grades[index.row()]
        
        if role == Qt.EditRole:
            if index.column() == 0:
                grade_item.course_name = value
            elif index.column() == 1:
                grade_item.assignment_name = value
            elif index.column() == 2:
                try:
                    grade_item.grade = float(value) if value else None
                except ValueError:
                    grade_item.grade = None
            elif index.column() == 3:
                try:
                    grade_item.max_grade = float(value) if value else None
                except ValueError:
                    grade_item.max_grade = None
            elif index.column() == 4:
                grade_item.percentage = value
            elif index.column() == 5:
                grade_item.grade_date = value
            
            self.dataChanged.emit(self.index(index.row(), 0), self.index(index.row(), self.columnCount() - 1))
            return True
        
        return False
    
    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable
    
    def add_grade(self, grade_item):
        """Add a new grade item"""
        self.beginInsertRows(QModelIndex(), len(self.grades), len(self.grades))
        self.grades.append(grade_item)
        self.endInsertRows()
        self.data_changed.emit(self.grades)
    
    def clear_grades(self):
        """Clear all grades"""
        self.beginResetModel()
        self.grades.clear()
        self.endResetModel()
        self.data_changed.emit(self.grades)
    
    def update_grades(self, new_grades):
        """Update all grades with new data"""
        self.beginResetModel()
        self.grades = new_grades
        self.endResetModel()
        self.data_changed.emit(self.grades)
    
    def get_grades(self):
        """Get all grades as a list"""
        return self.grades.copy()
    
    def get_grades_by_course(self, course_name):
        """Get grades for a specific course"""
        return [grade for grade in self.grades if grade.course_name == course_name]
    
    def get_course_summary(self, course_name):
        """Get summary statistics for a course"""
        course_grades = self.get_grades_by_course(course_name)
        if not course_grades:
            return None
        
        total_achieved = sum(grade.grade for grade in course_grades if grade.grade is not None)
        total_possible = sum(grade.max_grade for grade in course_grades if grade.max_grade is not None)
        graded_count = sum(1 for grade in course_grades if grade.grade is not None)
        total_assignments = len(course_grades)
        
        percentage = (total_achieved / total_possible * 100) if total_possible > 0 else 0
        
        return {
            'total_achieved': total_achieved,
            'total_possible': total_possible,
            'percentage': percentage,
            'graded_assignments': graded_count,
            'total_assignments': total_assignments
        }
    
    def save_to_db(self):
        """Save grades to SQLite database"""
        try:
            db = DatabaseManager.get_instance()
            grades_data = [grade.to_dict() for grade in self.grades]
            db.save_grades(grades_data)
        except Exception as e:
            log_error_context(e, "Saving grades to database")
    
    def load_from_db(self):
        """Load grades from SQLite database"""
        try:
            db = DatabaseManager.get_instance()
            rows = db.load_grades()
            if rows:
                new_grades = []
                for row in rows:
                    # Map SQLite row to GradeItem
                    new_grades.append(GradeItem(
                        course_name=row['course_name'],
                        assignment_name=row['assignment_name'],
                        grade=row['grade'],
                        max_grade=row['max_grade'],
                        percentage=row['percentage'],
                        grade_date=row['grade_date'],
                        course_id=row['course_id'],
                        item_id=row['item_id']
                    ))
                self.grades = new_grades
                self.data_changed.emit(self.grades)
                return True
        except Exception as e:
            log_error_context(e, "Loading grades from database")
        return False

    def save_to_settings(self, settings):
        """DEPRECATED: Saves to DB instead of settings, for compatibility"""
        self.save_to_db()
    
    def load_from_settings(self, settings):
        """Load grades from DB, with fallback/migration from settings"""
        # Try loading from DB first
        if self.load_from_db():
            return True
            
        # Fallback to migration from settings if DB is empty
        try:
            grades_json = settings.value("grades/data")
            if grades_json:
                logger.info("Migrating grades from QSettings to SQLite")
                grades_data = json.loads(grades_json)
                self.grades = [GradeItem.from_dict(data) for data in grades_data]
                self.save_to_db()  # Persist migrated data to DB
                self.data_changed.emit(self.grades)
                
                # Optional: Clear old setting once migrated
                # settings.remove("grades/data")
                return True
        except Exception as e:
            log_error_context(e, "Migrating grades from settings")
        return False
    
    def compare_with_previous(self, current_grades, previous_grades):
        """Compare current grades with previous grades and return changes/details"""
        changes = []
        details = {
            'added_courses': set(),
            'removed_courses': set(),
            'grade_updates': [],
            'new_grades': [],
            'deadline_updates': []
        }
        
        # Get unique courses
        current_courses = {grade.course_name for grade in current_grades}
        previous_courses = {grade.course_name for grade in previous_grades}
        
        # Detect added/removed courses
        details['added_courses'] = current_courses - previous_courses
        details['removed_courses'] = previous_courses - current_courses
        
        for course in details['added_courses']:
            changes.append(f"Nuevo curso detectado: {course}")
        for course in details['removed_courses']:
            changes.append(f"Curso removido: {course}")
            
        # Create lookup dictionaries for efficient comparison
        current_lookup = {(grade.course_name, grade.item_id): grade for grade in current_grades if grade.item_id}
        previous_lookup = {(grade.course_name, grade.item_id): grade for grade in previous_grades if grade.item_id}
        
        # Check for new or changed grades
        for key, current_grade in current_lookup.items():
            if key in previous_lookup:
                previous_grade = previous_lookup[key]
                # Check grade change
                if current_grade.grade != previous_grade.grade:
                    if previous_grade.grade is not None:
                        change_msg = f"Calificación cambiada en {current_grade.course_name} - {current_grade.assignment_name}: {previous_grade.grade} → {current_grade.grade}"
                        details['grade_updates'].append({
                            'course': current_grade.course_name,
                            'assignment': current_grade.assignment_name,
                            'old_grade': previous_grade.grade,
                            'new_grade': current_grade.grade
                        })
                    else:
                        change_msg = f"Nueva calificación en {current_grade.course_name} - {current_grade.assignment_name}: {current_grade.grade}"
                        details['new_grades'].append({
                            'course': current_grade.course_name,
                            'assignment': current_grade.assignment_name,
                            'grade': current_grade.grade
                        })
                    changes.append(change_msg)
                
                # Check deadline/date change
                if current_grade.grade_date != previous_grade.grade_date and current_grade.grade_date:
                    change_msg = f"Fecha/Plazo actualizado en {current_grade.course_name} - {current_grade.assignment_name}: {current_grade.grade_date}"
                    details['deadline_updates'].append({
                        'course': current_grade.course_name,
                        'assignment': current_grade.assignment_name,
                        'new_date': current_grade.grade_date
                    })
                    changes.append(change_msg)
            else:
                # Strictly new assignment (if course wasn't just added)
                if current_grade.course_name not in details['added_courses']:
                    if current_grade.grade is not None:
                        change_msg = f"Nueva calificación en {current_grade.course_name} - {current_grade.assignment_name}: {current_grade.grade}"
                        details['new_grades'].append({
                            'course': current_grade.course_name,
                            'assignment': current_grade.assignment_name,
                            'grade': current_grade.grade
                        })
                        changes.append(change_msg)
        
        return changes, details

#!/usr/bin/env python3
"""
Enhanced launcher script for Verificador de Notas UNETI v3.0
This script provides comprehensive requirements checking and secure application launch
"""

import sys
import os
import subprocess
import importlib
import logging
import platform
from pathlib import Path

# Set up basic logging for the launcher
logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
logger = logging.getLogger('launcher')

def check_python_version():
    """Check if Python version meets requirements"""
    if sys.version_info < (3, 8):
        print("❌ Python 3.8 or higher is required")
        print(f"   Current version: {sys.version}")
        return False
    print(f"✅ Python version: {sys.version}")
    return True

def check_requirements_file():
    """Check if requirements.txt exists and is readable"""
    requirements_path = Path(__file__).parent / 'requirements.txt'
    if not requirements_path.exists():
        print("❌ requirements.txt not found")
        return False

    try:
        with open(requirements_path, 'r') as f:
            content = f.read()
        print("✅ requirements.txt found and readable")
        return True
    except Exception as e:
        print(f"❌ Error reading requirements.txt: {e}")
        return False

def install_missing_packages():
    """Install missing packages from requirements.txt"""
    requirements_path = Path(__file__).parent / 'requirements.txt'

    try:
        print("📦 Installing dependencies from requirements.txt...")
        result = subprocess.run([
            sys.executable, '-m', 'pip', 'install', '-r', str(requirements_path)
        ], capture_output=True, text=True, check=True)

        print("✅ Dependencies installed successfully")
        return True

    except subprocess.CalledProcessError as e:
        print(f"❌ Failed to install dependencies: {e.stderr}")
        return False
    except Exception as e:
        print(f"❌ Error installing dependencies: {e}")
        return False

def check_and_install_dependencies():
    """Check and install required dependencies"""
    print("🔍 Checking dependencies...")

    required_modules = {
        'PySide6': 'PySide6>=6.5.0',
        'requests': 'requests>=2.28.0',
        'keyring': 'keyring>=24.0.0',
        'cryptography': 'cryptography>=41.0.0'
    }

    missing_modules = []

    for module, package in required_modules.items():
        try:
            importlib.import_module(module)
            print(f"✅ {module} is available")
        except ImportError:
            print(f"❌ {module} is missing")
            missing_modules.append(package)

    if missing_modules:
        print(f"\n📦 Missing dependencies: {', '.join(missing_modules)}")
        if not install_missing_packages():
            return False

        # Verify installation
        print("🔍 Verifying installation...")
        for module, package in required_modules.items():
            try:
                importlib.import_module(module)
                print(f"✅ {module} is now available")
            except ImportError:
                print(f"❌ {module} still missing after installation")
                return False

    return True

def check_security_modules():
    """Check if our custom security modules can be imported"""
    print("🔒 Checking security modules...")

    security_modules = [
        'app.logger',
        'app.secure_settings',
        'app.config_dialog',
        'app.grade_checker'
    ]

    for module in security_modules:
        try:
            importlib.import_module(module)
            print(f"✅ {module} imported successfully")
        except ImportError as e:
            print(f"❌ Failed to import {module}: {e}")
            return False

    return True

def check_system_resources():
    """Check system resources and compatibility"""
    print("🖥️  Checking system compatibility...")

    # Check write permissions for logs directory
    try:
        log_dir = Path(__file__).parent / 'logs'
        log_dir.mkdir(exist_ok=True)
        test_file = log_dir / 'test_write.txt'
        test_file.write_text('test')
        test_file.unlink()  # Clean up
        print("✅ Log directory is writable")
    except Exception as e:
        print(f"⚠️  Cannot write to logs directory: {e}")
        return False

    # Basic system info check
    import platform
    print(f"✅ Platform: {platform.system()} {platform.release()}")
    print(f"✅ Architecture: {platform.architecture()[0]}")

    return True

def check_linux_system_dependencies():
    """Check for Linux system dependencies required for Qt GUI applications"""
    if platform.system() != "Linux":
        print("ℹ️  Not running on Linux, skipping system dependency check")
        return True

    print("🐧 Checking Linux system dependencies...")

    # Required system packages for Qt GUI applications
    required_packages = [
        'libxcb-cursor0',  # Specifically needed for Qt xcb platform plugin
    ]

    missing_packages = []

    for package in required_packages:
        try:
            # Check if package is installed using dpkg
            result = subprocess.run(['dpkg', '-l', package],
                                  capture_output=True, text=True, check=True)
            if package in result.stdout:
                print(f"✅ {package} is installed")
            else:
                missing_packages.append(package)
                print(f"❌ {package} is not installed")
        except (subprocess.CalledProcessError, FileNotFoundError):
            # dpkg not available or package not found
            missing_packages.append(package)
            print(f"❌ {package} is not installed")

    if missing_packages:
        print(f"\n📦 Missing system packages: {', '.join(missing_packages)}")
        print("These packages are required for the Qt GUI to work properly on Linux.")

        # Ask user if they want to install the missing packages
        try:
            response = input("Would you like to install these packages now? (y/N): ").strip().lower()
            if response in ['y', 'yes']:
                return install_linux_system_dependencies(missing_packages)
            else:
                print("⚠️  Skipping system package installation.")
                print("   You can install them manually with: sudo apt install -y libxcb-cursor0")
                return False
        except (EOFError, KeyboardInterrupt):
            print("\n⚠️  Installation cancelled by user.")
            return False

    return True

def install_linux_system_dependencies(packages):
    """Install Linux system dependencies"""
    print(f"📦 Installing system packages: {', '.join(packages)}")

    try:
        # Update package lists first
        print("📋 Updating package lists...")
        subprocess.run(['sudo', 'apt', 'update'], check=True)

        # Install packages
        cmd = ['sudo', 'apt', 'install', '-y'] + packages
        print(f"🔧 Running: {' '.join(cmd)}")
        subprocess.run(cmd, check=True)

        print("✅ System packages installed successfully!")
        return True

    except subprocess.CalledProcessError as e:
        print(f"❌ Failed to install system packages: {e}")
        print("   You may need to run this manually with sudo privileges.")
        return False
    except FileNotFoundError:
        print("❌ sudo or apt commands not found. Please install manually.")
        return False

def cleanup_qt_application():
    """Clean up any existing Qt application instances"""
    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QCoreApplication, QThread

        # Check if QApplication already exists
        app = QApplication.instance()
        if app is not None:
            logger.info("Found existing QApplication instance, cleaning up...")

            # Get all existing threads and clean them up
            if hasattr(app, 'threads'):
                for thread in app.threads():
                    if thread.isRunning():
                        logger.info("Terminating running thread...")
                        thread.quit()
                        if not thread.wait(1000):  # Wait up to 1 second
                            thread.terminate()
                            thread.wait(500)

            # Process any pending events
            if QCoreApplication.instance():
                QCoreApplication.processEvents()
                QCoreApplication.quit()

            # Wait a bit for cleanup
            import time
            time.sleep(0.1)

            # Check if cleanup was successful
            app = QApplication.instance()
            if app is not None:
                logger.warning("QApplication instance still exists after cleanup attempt")
            else:
                logger.info("QApplication cleanup successful")
        else:
            logger.info("No existing QApplication instance found")
    except Exception as e:
        logger.warning(f"Error during QApplication cleanup: {e}")

def main():
    """Enhanced main application entry point with comprehensive checks"""
    print("🚀 Verificador de Notas UNETI v3.1 Launcher")
    print("=" * 50)

    # Step 1: Python version check
    if not check_python_version():
        return 1

    # Step 2: Requirements file check
    if not check_requirements_file():
        return 1

    # Step 3: Dependencies check and installation
    if not check_and_install_dependencies():
        return 1

    # Step 4: Security modules check
    if not check_security_modules():
        return 1

    # Step 5: System resources check
    if not check_system_resources():
        print("⚠️  System compatibility issues detected, but continuing...")

    # Step 6: Linux system dependencies check (Linux only)
    if not check_linux_system_dependencies():
        print("❌ Linux system dependencies check failed.")
        print("   Please install the missing packages and try again.")
        return 1

    # Step 7: Clean up any existing Qt applications
    print("🧹 Cleaning up any existing Qt application instances...")
    cleanup_qt_application()

    # Step 8: Launch application
    print("\n🎯 All checks passed! Launching application...")
    try:
        # Add current directory to Python path
        current_dir = os.path.dirname(os.path.abspath(__file__))
        if current_dir not in sys.path:
            sys.path.insert(0, current_dir)

        # Import and run the main application
        from main import main as app_main
        logger.info("Application launched successfully")
        return app_main()

    except ImportError as e:
        print("❌ Error importing application modules:")
        print(f"   {e}")
        print("\nThis should not happen after dependency checks. Please report this issue.")
        return 1

    except Exception as e:
        print(f"❌ Unexpected error launching application: {e}")
        logger.error(f"Application launch failed: {e}")
        return 1

if __name__ == "__main__":
    try:
        exit_code = main()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n\n👋 Application interrupted by user")
        sys.exit(0)
    except Exception as e:
        print(f"❌ Critical error in launcher: {e}")
        sys.exit(1)

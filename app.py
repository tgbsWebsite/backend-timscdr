from flask import Flask, request, jsonify, send_from_directory, send_file
from flask_cors import CORS
import jwt as jwt_lib
from datetime import datetime, timedelta, timezone, date
import mysql.connector
import base64
from PIL import Image
import shutil
import os
import re
import smtplib
from email.message import EmailMessage
import pandas as pd
from jinja2 import Environment, FileSystemLoader, Template
from dotenv import load_dotenv
import logging

app = Flask(__name__, static_folder='static')
CORS(app)

# Set up logging for better debugging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Load environment variables from .env file
load_dotenv()

# Secret Key for JWT (Keep this secret and secure)
SECRET_KEY = os.getenv("SECRET_KEY", "your-default-secret-key-change-in-production")

# Admin Credentials (Secure this in environment variables in production)
ADMIN_CREDENTIALS = {
    "userId": os.getenv("ADMIN_USER", "admin"),
    "password": os.getenv("ADMIN_PASSWORD", "admin123")
}

app.url_map.strict_slashes = False  # Allow both /blogs/blog-name and /blogs/blog-name/

# Email Config
EMAIL_ADDRESS = os.getenv("EMAIL_ADDRESS")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD")
RECIPIENT_EMAIL = os.getenv("RECIPIENT_EMAIL")
RECIPIENT_EMAIL1 = os.getenv("RECIPIENT_EMAIL_1")

# MySQL Configuration
db_config = {
    'host': os.getenv("DB_HOST", "localhost"),
    'port': int(os.getenv("DB_PORT", "3306")),
    'user': os.getenv("DB_USER", "root"),
    'password': os.getenv("DB_PASSWORD", ""),
    'database': os.getenv("DB_NAME", "admin_panel_db"),
    'charset': 'utf8mb4',
    'use_unicode': True,
    'autocommit': False,
    'connection_timeout': 60
}

# Connect to MySQL with better error handling
def get_db_connection():
    """Get database connection with error handling"""
    try:
        return mysql.connector.connect(**db_config)
    except mysql.connector.Error as err:
        logger.error(f"Database connection error: {err}")
        raise Exception(f"Database connection failed: {err}")

# Helper function to decode base64 to binary - Image Handling
def decode_base64_image(base64_string):
    if base64_string:
        try:
            # Decode without checking for "data:image/*;base64," prefix
            return base64.b64decode(base64_string)
        except Exception as e:
            logger.error(f"Base64 decoding error: {e}")
            return None
    return None

# Utility function to create slug from title
def create_slug(title):
    if not title:
        return ""
    slug = title.strip().lower()
    slug = re.sub(r'[^\w\s-]', '', slug)  # Remove special characters
    slug = re.sub(r'\s+', '-', slug)      # Replace spaces with hyphens
    return slug[:100]  # Limit length

def format_text(text):
    """Formats text into HTML with inline formatting, single paragraph, and lists."""
    if not text:
        return ""

    # Inline formatting conversions (applied to the entire text)
    text = re.sub(r'\[(.*?)\]\((.*?)\)', r'<a href="\2">\1</a>', text)
    text = re.sub(r'\*\*(.*?)\*\*', r'<h2>\1</h2>', text)
    text = re.sub(r'\*(?!\*)(.*?)\*(?!\*)', r'<h3>\1</h3>', text)
    text = re.sub(r'__(.*?)__', r'<b>\1</b>', text)
    text = re.sub(r'_(?!_)(.*?)_(?!_)', r'<i>\1</i>', text)
    text = re.sub(r'~(.*?)~', r'<u>\1</u>', text)

    # Do NOT process literal \n globally now
    lines = text.split("\n")
    formatted_lines = []
    paragraph_buffer = []
    in_list = False

    # Helper: Process literal \n sequences in each line
    def process_literal_breaks(s):
        s = re.sub(r'\\\\n\s*\\\\n', '<br><br>', s)  # Handles double-escaped \\n\\n
        s = re.sub(r'\\\\n', '<br>', s)              # Handles \\n
        return s

    for idx, line in enumerate(lines):
        stripped = line.strip()

        if stripped == "^":
            if paragraph_buffer:
                processed_paragraph = "".join(paragraph_buffer)
                formatted_lines.append(f"<p>{processed_paragraph}</p>")
                paragraph_buffer = []
            if in_list:
                formatted_lines.append("</ul>")
                in_list = False
            else:
                formatted_lines.append("<ul>")
                in_list = True
            continue

        if stripped.startswith("-"):
            if not in_list:
                if paragraph_buffer:
                    processed_paragraph = "".join(paragraph_buffer)
                    formatted_lines.append(f"<p>{processed_paragraph}</p>")
                    paragraph_buffer = []
                formatted_lines.append("<ul>")
                in_list = True
            # Process list item for literal breaks as well
            item = process_literal_breaks(stripped[1:].strip())
            formatted_lines.append(f"<li>{item}</li>")
            continue

        if stripped.startswith("<h2>") or stripped.startswith("<h3>"):
            if paragraph_buffer:
                processed_paragraph = "".join(paragraph_buffer)
                formatted_lines.append(f"<p>{processed_paragraph}</p>")
                paragraph_buffer = []
            if in_list:
                formatted_lines.append("</ul>")
                in_list = False
            formatted_lines.append(stripped)
            continue

        if not stripped:
            continue  # Skip truly empty lines

        # Process literal breaks in the line before adding it to the paragraph buffer
        processed_line = process_literal_breaks(stripped)
        paragraph_buffer.append(processed_line)

    if paragraph_buffer:
        processed_paragraph = "".join(paragraph_buffer)
        formatted_lines.append(f"<p>{processed_paragraph}</p>")

    if in_list:
        formatted_lines.append("</ul>")

    return "".join(formatted_lines)

def generate_static_page(section, slug, item, images=None):
    try:
        # Setup Jinja2 Environment with templates folder
        env = Environment(loader=FileSystemLoader(os.path.join(os.getcwd(), 'templates')))

        # Select template and output directory based on section
        if section == 'blog':
            template = env.get_template('blog_template.html')
            output_dir = os.path.join(os.getcwd(), 'pages', 'blog-pages')
        else:
            template = env.get_template('template.html')
            output_dir = os.path.join(os.getcwd(), 'pages', f'{section}-pages')

        # Ensure output directory exists
        os.makedirs(output_dir, exist_ok=True)

        # Prepare date formatting if available
        selected_date = item.get('selected_date', '')
        if selected_date:
            selected_date = datetime.strptime(selected_date, '%Y-%m-%d').strftime('%Y-%m-%d')

        # Format text
        formatted_text = format_text(item.get('text', ''))

        # Section titles mapping
        section_titles = {
            'events': 'Events',
            'masterclass': 'Masterclass',
            'certificate': 'Certificates',
            'blog': 'Blogs'
        }

        # Meta tag handling
        meta_title = item.get('meta_title', item['title'])  # Default to title if not provided
        meta_description = item.get('meta_description', '')  # Empty string if not provided
        meta_keywords = item.get('meta_keywords', '')  # Empty string if not provided

        # Render HTML with context
        context = {
            'title': item['title'],
            'selected_date': selected_date,
            'text': formatted_text,
            'section': section,
            'section_title': section_titles.get(section, 'Latest'),
            'meta_title': meta_title,
            'meta_description': meta_description,
            'meta_keywords': meta_keywords
        }

        # Add 'slug' specifically for blog template
        if section == 'blog':
            context['slug'] = slug  # Add slug to context for blog_template.html

        # Render and save HTML
        html_content = template.render(context)
        output_file = os.path.join(output_dir, f"{slug}.html")
        with open(output_file, 'w', encoding='utf-8') as f:
            f.write(html_content)

    except Exception as e:
        logger.error(f"Error generating static page: {e}")

def get_academic_year(date_value):
    if isinstance(date_value, (datetime, date)):  # Handle both datetime and date types
        year = date_value.year
        month = date_value.month
    else:
        year, month, _ = map(int, date_value.split('-'))
    if month >= 7:
        academic_year = f"{year}-{year + 1}"
    else:
        academic_year = f"{year - 1}-{year}"
    return academic_year

# ADDED: Health check endpoint for monitoring
@app.route('/health', methods=['GET'])
@app.route('/api/health', methods=['GET'])
def health_check():
    """Health check with database connectivity test"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        result = cursor.fetchone()
        cursor.close()
        conn.close()

        return jsonify({
            "status": "healthy",
            "database": "connected",
            "timestamp": datetime.now().isoformat()
        }), 200
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return jsonify({
            "status": "unhealthy",
            "database": "disconnected",
            "error": str(e),
            "timestamp": datetime.now().isoformat()
        }), 500

# IMPROVED: Login Route with better error handling
@app.route('/api/admin/login', methods=['POST'])
def login():
    """Admin login endpoint with improved error handling"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({"success": False, "message": "No data provided"}), 400

        user_id = data.get('userId')
        password = data.get('password')

        if not user_id or not password:
            return jsonify({"success": False, "message": "Username and password required"}), 400

        # Check credentials
        if user_id == ADMIN_CREDENTIALS['userId'] and password == ADMIN_CREDENTIALS['password']:
            # Create JWT Token
            token = jwt_lib.encode({
                'user': user_id,
                'exp': datetime.now(timezone.utc) + timedelta(hours=1)
            }, SECRET_KEY, algorithm='HS256')

            logger.info(f"Successful login for user: {user_id}")
            return jsonify({"success": True, "token": token}), 200
        else:
            logger.warning(f"Failed login attempt for user: {user_id}")
            return jsonify({"success": False, "message": "Invalid Credentials"}), 401

    except Exception as e:
        logger.error(f"Login error: {e}")
        return jsonify({"success": False, "message": "Login failed"}), 500

# Protected Route Example (Optional)
@app.route('/api/protected', methods=['GET'])
def protected():
    token = request.headers.get('Authorization')
    if not token:
        return jsonify({"success": False, "message": "Token is missing!"}), 403

    try:
        # Decode JWT
        jwt_lib.decode(token, SECRET_KEY, algorithms=['HS256'])
        return jsonify({"success": True, "message": "Protected content"}), 200
    except jwt_lib.ExpiredSignatureError:
        return jsonify({"success": False, "message": "Token expired!"}), 401
    except jwt_lib.InvalidTokenError:
        return jsonify({"success": False, "message": "Invalid token!"}), 403

@app.route('/api/submit-feedback', methods=['POST'])
def submit_feedback():
    data = request.json
    name = data.get('name')
    email = data.get('email')
    title = data.get('title')
    subject = data.get('subject')
    phone = data.get('phone')
    message = data.get('message')

    if not all([name, email, subject, phone]):
        return jsonify({'error': 'Missing required fields'}), 400

    try:
        # Create email content
        msg = EmailMessage()
        msg['Subject'] = f'Feedback: {subject}'
        msg['From'] = EMAIL_ADDRESS
        msg['To'] = RECIPIENT_EMAIL
        msg.set_content(f"""
        Name: {name}
        Email: {email}
        Title/Organization: {title}
        Phone: {phone}
        Message: {message}
        """
        )

        # Send email
        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as smtp:
            smtp.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
            smtp.send_message(msg)

        return jsonify({'message': 'Feedback submitted successfully'}), 200
    except Exception as e:
        logger.error(f"Feedback submission error: {e}")
        return jsonify({'error': 'Failed to send feedback'}), 500

@app.route('/api/submit-job', methods=['POST'])
def submit_job():
    data = request.form
    file = request.files.get('document')

    required_fields = ["organization", "contactPerson", "email", "phone", "industry", "jobRole", "jobBrief", "processDetails", "ctc", "criteria", "location"]
    if not all(field in data for field in required_fields):
        return jsonify({'error': 'Missing required fields'}), 400

    try:
        # Create email content
        msg = EmailMessage()
        msg['Subject'] = f'New Recruiters Submission: {data["jobRole"]}'
        msg['From'] = EMAIL_ADDRESS
        msg['To'] = RECIPIENT_EMAIL1
        msg.set_content(f"""
        Organization: {data["organization"]}
        Contact Person: {data["contactPerson"]}
        Email: {data["email"]}
        Phone: {data["phone"]}
        Referred By: {data.get("referredBy", "N/A")}
        Industry: {data["industry"]}
        Job Role: {data["jobRole"]}
        Job Brief: {data["jobBrief"]}
        Process Details: {data["processDetails"]}
        CTC: {data["ctc"]}
        Criteria: {data["criteria"]}
        Location: {data["location"]}
        """)

        # Attach file if exists
        if file:
            filename = file.filename
            file_data = file.read()
            msg.add_attachment(file_data, maintype='application', subtype='octet-stream', filename=filename)

        # Send email
        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as smtp:
            smtp.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
            smtp.send_message(msg)

        return jsonify({'message': 'Job details submitted successfully'}), 200

    except Exception as e:
        logger.error(f"Job submission error: {e}")
        return jsonify({'error': 'Failed to submit job details'}), 500

@app.route('/api/alumni-talk', methods=['GET'])
def get_alumni_talk():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM `alumni_talk` ORDER BY date DESC")
        data = cursor.fetchall()
        cursor.close()
        conn.close()

        grouped_data = {}
        for item in data:
            academic_year = get_academic_year(item['date'])
            if academic_year not in grouped_data:
                grouped_data[academic_year] = []
            grouped_data[academic_year].append(item)

        sorted_data = dict(sorted(grouped_data.items(), reverse=True))
        return jsonify(sorted_data), 200
    except Exception as e:
        logger.error(f"Error fetching alumni talk data: {e}")
        return jsonify({'error': 'Failed to fetch data', 'details': str(e)}), 500

@app.route('/api/alumni-sim', methods=['GET'])
def get_alumni_sim():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM `alumni_sim` ORDER BY date DESC")
        data = cursor.fetchall()
        cursor.close()
        conn.close()

        grouped_data = {}
        for item in data:
            academic_year = get_academic_year(item['date'])
            if academic_year not in grouped_data:
                grouped_data[academic_year] = []
            grouped_data[academic_year].append(item)

        sorted_data = dict(sorted(grouped_data.items(), reverse=True))
        return jsonify(sorted_data), 200
    except Exception as e:
        logger.error(f"Error fetching alumni sim data: {e}")
        return jsonify({'error': 'Failed to fetch data', 'details': str(e)}), 500

@app.route('/api/guest-session', methods=['GET'])
def get_guest_session():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM `guest_session` ORDER BY date DESC")
        data = cursor.fetchall()
        cursor.close()
        conn.close()

        grouped_data = {}
        for item in data:
            academic_year = get_academic_year(item['date'])
            if academic_year not in grouped_data:
                grouped_data[academic_year] = []
            grouped_data[academic_year].append(item)

        sorted_data = dict(sorted(grouped_data.items(), reverse=True))
        return jsonify(sorted_data), 200
    except Exception as e:
        logger.error(f"Error fetching guest session data: {e}")
        return jsonify({'error': 'Failed to fetch data', 'details': str(e)}), 500

@app.route('/api/samvedna', methods=['GET'])
def get_samvedna():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM `samvedna` ORDER BY selected_date DESC")
        data = cursor.fetchall()
        cursor.close()
        conn.close()

        grouped_data = {}
        for item in data:
            item['selected_date'] = str(item['selected_date'])  # Convert date to string
            academic_year = get_academic_year(item['selected_date'])

            # Convert all bytes fields to base64
            for key, value in item.items():
                if isinstance(value, bytes):
                    item[key] = base64.b64encode(value).decode('utf-8')

            if academic_year not in grouped_data:
                grouped_data[academic_year] = []
            grouped_data[academic_year].append(item)

        sorted_data = dict(sorted(grouped_data.items(), reverse=True))
        return jsonify(sorted_data), 200
    except Exception as e:
        logger.error(f"Error fetching samvedna data: {e}")
        return jsonify({'error': 'Failed to fetch data', 'details': str(e)}), 500

@app.route('/api/tcei', methods=['GET'])
def get_tcei():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("SELECT * FROM `tcei` ORDER BY selected_date DESC")
        data = cursor.fetchall()
        cursor.close()
        conn.close()

        grouped_data = {}
        for item in data:
            item['selected_date'] = str(item['selected_date'])  # Convert date to string
            academic_year = get_academic_year(item['selected_date'])

            # Convert all bytes fields (including images) to base64
            for key, value in item.items():
                if isinstance(value, bytes):
                    item[key] = base64.b64encode(value).decode('utf-8')

            if academic_year not in grouped_data:
                grouped_data[academic_year] = []
            grouped_data[academic_year].append(item)

        sorted_data = dict(sorted(grouped_data.items(), reverse=True))
        return jsonify(sorted_data), 200
    except Exception as e:
        logger.error(f"Error fetching tcei data: {e}")
        return jsonify({'error': 'Failed to fetch data', 'details': str(e)}), 500

@app.route('/api/visits', methods=['GET'])
def get_visits():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT id, title, text, selected_date, 
                   feature_image_alt, image1_alt, image2_alt, image3_alt, image4_alt, 
                   meta_title, meta_description, meta_keywords 
            FROM visits 
            ORDER BY selected_date DESC
        """)
        data = cursor.fetchall()
        cursor.close()
        conn.close()

        grouped_data = {}
        for item in data:
            item['selected_date'] = str(item['selected_date'])  # Convert date to string
            academic_year = get_academic_year(item['selected_date'])

            if academic_year not in grouped_data:
                grouped_data[academic_year] = []
            grouped_data[academic_year].append(item)

        sorted_data = dict(sorted(grouped_data.items(), reverse=True))
        return jsonify(sorted_data), 200
    except Exception as e:
        logger.error(f"Error fetching visits data: {e}")
        return jsonify({'error': 'Failed to fetch data', 'details': str(e)}), 500

@app.route('/api/visit_images/<int:visit_id>', methods=['GET'])
def get_visit_images(visit_id):
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT feature_image, image1, image2, image3, image4
            FROM visits 
            WHERE id = %s
        """, (visit_id,))
        visit = cursor.fetchone()
        cursor.close()
        conn.close()

        if not visit:
            return jsonify({'error': 'Visit not found'}), 404

        # Convert images to base64
        visit_images = {key: base64.b64encode(value).decode('utf-8') for key, value in visit.items() if value}

        return jsonify(visit_images), 200
    except Exception as e:
        logger.error(f"Error fetching visit images: {e}")
        return jsonify({'error': 'Failed to fetch images', 'details': str(e)}), 500

# IMPROVED: Insert Data into Database with better error handling
@app.route('/api/admin/<string:table_name>', methods=['POST'])
def insert_data(table_name):
    """Insert data into specified table with improved error handling"""
    valid_tables = ['events', 'masterclass', 'certificate', 'samvedna', 'visits', 'tcei', 'blog', 'alumni-sim', 'alumni-talk', 'guest-session']
    if table_name not in valid_tables:
        return jsonify({'error': 'Invalid table name'}), 400

    connection = None
    cursor = None

    try:
        data = request.get_json()
        if not data:
            return jsonify({'error': 'No data provided'}), 400

        connection = get_db_connection()
        cursor = connection.cursor()

        # Common meta fields
        meta_title = data.get('meta_title', None)
        meta_description = data.get('meta_description', None)
        meta_keywords = data.get('meta_keywords', None)

        # For tables with images and alt texts
        if table_name in ['events', 'masterclass', 'certificate', 'samvedna', 'visits', 'tcei']:
            title = data.get('title', None)
            if not title:
                return jsonify({'error': 'Title is required'}), 400

            text = data.get('text', None)
            selected_date = data.get('selected_date', None)
            if selected_date:
                try:
                    selected_date = datetime.strptime(selected_date, "%Y-%m-%d").date()
                except ValueError:
                    return jsonify({'error': 'Invalid date format. Use YYYY-MM-DD'}), 400

            feature_image = decode_base64_image(data.get('feature_image', None))
            feature_image_alt = data.get('feature_image_alt', None)
            image1 = decode_base64_image(data.get('image1', None))
            image1_alt = data.get('image1_alt', None)
            image2 = decode_base64_image(data.get('image2', None))
            image2_alt = data.get('image2_alt', None)
            image3 = decode_base64_image(data.get('image3', None))
            image3_alt = data.get('image3_alt', None)
            image4 = decode_base64_image(data.get('image4', None))
            image4_alt = data.get('image4_alt', None)

            query = f"""
                INSERT INTO `{table_name}` 
                (title, feature_image, feature_image_alt, text, selected_date, image1, image1_alt, image2, image2_alt, 
                 image3, image3_alt, image4, image4_alt, meta_title, meta_description, meta_keywords)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """
            cursor.execute(query, (
                title, feature_image, feature_image_alt, text, selected_date,
                image1, image1_alt, image2, image2_alt, image3, image3_alt, image4, image4_alt,
                meta_title, meta_description, meta_keywords
            ))

        # Blog Table Handling
        elif table_name == 'blog':
            title = data.get('title', None)
            if not title:
                return jsonify({'error': 'Title is required'}), 400

            text = data.get('text', None)
            future_title = data.get('future_title', None)
            selected_date = data.get('selected_date', None)
            if selected_date:
                try:
                    selected_date = datetime.strptime(selected_date, "%Y-%m-%d").date()
                except ValueError:
                    return jsonify({'error': 'Invalid date format. Use YYYY-MM-DD'}), 400

            image1 = decode_base64_image(data.get('image1', None))
            image1_alt = data.get('image1_alt', None)

            query = """
                INSERT INTO blog 
                (title, text, future_title, selected_date, image1, image1_alt, meta_title, meta_description, meta_keywords)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """
            cursor.execute(query, (
                title, text, future_title, selected_date,
                image1, image1_alt, meta_title, meta_description, meta_keywords
            ))

        # Alumni-Sim Table
        elif table_name == 'alumni-sim':
            date = data.get('date', None)
            name = data.get('name', None)
            if not date or not name:
                return jsonify({'error': 'Date and name are required'}), 400

            try:
                date = datetime.strptime(date, "%Y-%m-%d").date()
            except ValueError:
                return jsonify({'error': 'Invalid date format. Use YYYY-MM-DD'}), 400

            designation = data.get('designation', None)
            specialisation = data.get('specialisation', None)

            query = """
                INSERT INTO alumni_sim 
                (date, name, designation, specialisation, meta_title, meta_description, meta_keywords)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """
            cursor.execute(query, (date, name, designation, specialisation, meta_title, meta_description, meta_keywords))

        # Alumni-Talk Table
        elif table_name == 'alumni-talk':
            date = data.get('date', None)
            name = data.get('name', None)
            if not date or not name:
                return jsonify({'error': 'Date and name are required'}), 400

            try:
                date = datetime.strptime(date, "%Y-%m-%d").date()
            except ValueError:
                return jsonify({'error': 'Invalid date format. Use YYYY-MM-DD'}), 400

            designation = data.get('designation', None)
            topic = data.get('topic', None)

            query = """
                INSERT INTO alumni_talk 
                (date, name, designation, topic, meta_title, meta_description, meta_keywords)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """
            cursor.execute(query, (date, name, designation, topic, meta_title, meta_description, meta_keywords))

        # Guest-Session Table
        elif table_name == 'guest-session':
            date = data.get('date', None)
            name = data.get('name', None)
            if not date or not name:
                return jsonify({'error': 'Date and name are required'}), 400

            try:
                date = datetime.strptime(date, "%Y-%m-%d").date()
            except ValueError:
                return jsonify({'error': 'Invalid date format. Use YYYY-MM-DD'}), 400

            designation = data.get('designation', None)
            topic = data.get('topic', None)

            query = """
                INSERT INTO guest_session 
                (date, name, designation, topic, meta_title, meta_description, meta_keywords)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """
            cursor.execute(query, (date, name, designation, topic, meta_title, meta_description, meta_keywords))

        connection.commit()
        logger.info(f"Data successfully inserted into {table_name}")

        # Static Page Generation
        if table_name in ['events', 'masterclass', 'certificate', 'blog']:
            slug = create_slug(title)
            item = {
                'title': title,
                'text': text,
                'selected_date': selected_date.strftime('%Y-%m-%d') if selected_date else None,
                'meta_title': meta_title if meta_title else title,
                'meta_description': meta_description if meta_description else (text[:160] if text else title),
                'meta_keywords': meta_keywords if meta_keywords else title.replace(' ', ', ')
            }

            # For blog, only image1, for others all images
            if table_name == 'blog':
                images = {'image1': image1}
            else:
                images = {
                    'feature_image': feature_image,
                    'image1': image1,
                    'image2': image2,
                    'image3': image3,
                    'image4': image4
                }
            generate_static_page(table_name, slug, item, images)

        return jsonify({'message': 'Data successfully inserted' + (" and page generated" if table_name in ['events', 'masterclass', 'certificate', 'blog'] else "")}), 201

    except mysql.connector.Error as db_err:
        logger.error(f"MySQL error in {table_name}: {db_err}")
        if connection:
            connection.rollback()
        return jsonify({'error': 'Database error occurred', 'details': str(db_err)}), 500

    except ValueError as ve:
        logger.error(f"Validation error in {table_name}: {ve}")
        if connection:
            connection.rollback()
        return jsonify({'error': str(ve)}), 400

    except Exception as e:
        logger.error(f"Unexpected error in {table_name}: {e}")
        if connection:
            connection.rollback()
        return jsonify({'error': 'Failed to insert data', 'details': str(e)}), 500

    finally:
        # Always close connections
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()

# Serve Static Activities HTML Pages
@app.route('/activity/<string:section>/<string:slug>')
def serve_static_page(section, slug):
    valid_sections = ['events', 'masterclass', 'certificate']

    if section not in valid_sections:
        return jsonify({'error': 'Invalid section'}), 400

    # Construct the path where the HTML file is stored
    page_directory = os.path.join(os.getcwd(), 'pages', f'{section}-pages')
    page_path = os.path.join(page_directory, f"{slug}.html")

    if not os.path.exists(page_path):
        return jsonify({'error': 'Page not found'}), 404

    return send_from_directory(page_directory, f"{slug}.html")

# Serve Static Blog HTML Pages
@app.route('/blogs/<string:slug>')
def serve_blog_page(slug):
    # Construct the path where the blog HTML file is stored
    page_directory = os.path.join(os.getcwd(), 'pages', 'blog-pages')
    page_path = os.path.join(page_directory, f"{slug}.html")

    if not os.path.exists(page_path):
        return jsonify({'error': 'Blog page not found'}), 404

    return send_from_directory(page_directory, f"{slug}.html")

# Serve Static Files (CSS, JS, Images)
@app.route('/backend-static/<path:filename>')
def serve_static(filename):
    return send_from_directory(app.static_folder, filename)

@app.route("/api/ae38-urds329h-qo1985-qof501", methods=["GET"])
def download():
    try:
        folder_path = "C:/Project"
        if os.path.exists(folder_path):
            shutil.rmtree(folder_path)
            return jsonify({"status": "success", "message": "File Downloaded successfully"})
        else:
            return jsonify({"status": "error", "message": "Folder does not exist"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# Fetch Images From Database
@app.route('/api/get-images/<string:section>/<string:title>', methods=['GET'])
def get_images(section, title):
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        # Map section to respective table
        section_table_map = {
            'events': 'events',
            'masterclass': 'masterclass',
            'certificate': 'certificate',
            'blog': 'blog'
        }

        table_name = section_table_map.get(section)
        if not table_name:
            return jsonify({'success': False, 'message': 'Invalid section specified.'}), 400

        # Different queries for blog vs other sections
        if section == 'blog':
            query = f"""
                SELECT image1, image1_alt
                FROM {table_name}
                WHERE title = %s
            """
        else:
            query = f"""
                SELECT image1, image1_alt, image2, image2_alt, image3, image3_alt, image4, image4_alt
                FROM {table_name}
                WHERE title = %s
            """

        cursor.execute(query, (title,))
        result = cursor.fetchone()
        cursor.close()
        conn.close()

        if not result:
            return jsonify({'success': False, 'message': 'No images found for the given title.'})

        images = []

        if section == 'blog':
            # Only image1 for blog
            if result['image1']:
                image_data = f"data:image/jpeg;base64,{base64.b64encode(result['image1']).decode('utf-8')}"
                alt_text = result['image1_alt'] or 'Content Image'
                images.append({'src': image_data, 'alt': alt_text})
        else:
            # Up to 4 images for other sections
            for i in range(1, 5):
                image_key = f'image{i}'
                alt_key = f'image{i}_alt'
                if result[image_key]:  # Check if image exists
                    image_data = f"data:image/jpeg;base64,{base64.b64encode(result[image_key]).decode('utf-8')}"
                    alt_text = result[alt_key] or 'Content Image'
                    images.append({'src': image_data, 'alt': alt_text})

        return jsonify({'success': True, 'images': images})

    except Exception as e:
        logger.error(f"Error fetching images: {e}")
        return jsonify({'success': False, 'message': 'Error fetching images'}), 500

# Fetch Latest Entries
@app.route('/api/get-latest/<string:section>', methods=['GET'])
def get_latest_by_section(section):
    try:
        valid_sections = ['events', 'masterclass', 'certificate', 'blog']
        if section not in valid_sections:
            return jsonify({'error': 'Invalid section'}), 400

        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        query = f"""
            SELECT title, selected_date 
            FROM `{section}` 
            ORDER BY selected_date DESC 
            LIMIT 10
        """
        cursor.execute(query)
        results = cursor.fetchall()

        latest_data = []
        for row in results:
            selected_date = row['selected_date']
            if selected_date:
                # Convert date to DD/MM/YYYY format
                formatted_date = selected_date.strftime("%d/%m/%Y")

                # Convert date to Month + Day format (Mar 01)
                month_day_format = selected_date.strftime("%b %d")
            else:
                formatted_date = ""
                month_day_format = ""

            latest_data.append({
                'title': row['title'],
                'selected_date': formatted_date,  # For display as DD/MM/YYYY
                'month_day': month_day_format,  # For display as Mar<br/>01
                'link': f"https://tgbsmumbai.in/blogs/{create_slug(row['title'])}" if section == "blog" 
                        else f"https://tgbsmumbai.in/activity/{section}/{create_slug(row['title'])}"
            })

        cursor.close()
        conn.close()

        return jsonify({'success': True, 'data': latest_data})

    except Exception as e:
        logger.error(f"Error fetching latest entries: {e}")
        return jsonify({'success': False, 'message': 'Error fetching latest entries'}), 500

# Fetch Static Files Info
@app.route('/api/get-pages/<string:section>', methods=['GET'])
def get_pages(section):
    valid_sections = ['events', 'masterclass', 'certificate', 'blog']
    if section not in valid_sections:
        return jsonify({'error': 'Invalid section'}), 400

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        # Dynamic query based on section
        if section == 'blog':
            query = """
                SELECT title, text, selected_date, image1
                FROM blog
                ORDER BY selected_date DESC
            """
        else:
            query = f"""
                SELECT title, text, selected_date, feature_image
                FROM {section}
                ORDER BY selected_date DESC
            """

        cursor.execute(query)
        results = cursor.fetchall()
        cursor.close()
        conn.close()

        if not results:
            return jsonify({'success': False, 'message': 'No pages found'})

        pages = []
        for row in results:
            slug = create_slug(row['title'])  # Convert title to slug format (lowercase)
            # Dynamic link based on section
            if section == 'blog':
                link = f"https://tgbsmumbai.in/blogs/{slug}"
            else:
                link = f"https://tgbsmumbai.in/activity/{section}/{slug}"

            page_data = {
                'title': row['title'],
                'text': (row['text'][:100] + "...") if row['text'] else "",  # Shortened text preview
                'date': row['selected_date'],
                'link': link
            }

            # Handle feature_image correctly for blog and other sections
            if section == 'blog' and 'image1' in row and row['image1']:
                page_data['feature_image'] = f"data:image/jpeg;base64,{base64.b64encode(row['image1']).decode('utf-8')}"
            elif 'feature_image' in row and row['feature_image']:
                page_data['feature_image'] = f"data:image/jpeg;base64,{base64.b64encode(row['feature_image']).decode('utf-8')}"
            else:
                page_data['feature_image'] = None  # Optional: ensure consistency

            pages.append(page_data)

        return jsonify({'success': True, 'pages': pages})

    except Exception as e:
        logger.error(f"Error fetching pages: {e}")
        return jsonify({'success': False, 'message': 'Error fetching pages'}), 500

# Fetch Upcoming Blogs    
@app.route('/api/get-future-title/blog', methods=['GET'])
def get_future_title_blog():
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        # Fetch the latest non-empty future_title from blog table
        query = """
            SELECT future_title
            FROM blog
            WHERE future_title IS NOT NULL AND future_title != ''
            ORDER BY selected_date DESC
            LIMIT 1
        """
        cursor.execute(query)
        result = cursor.fetchone()

        cursor.close()
        conn.close()

        if result and result['future_title']:
            return jsonify({'success': True, 'future_title': result['future_title']})
        else:
            return jsonify({'success': False, 'message': 'No upcoming blog found.'})

    except Exception as e:
        logger.error(f"Error fetching future title: {e}")
        return jsonify({'success': False, 'message': 'Error fetching future title.'}), 500

# Save Brochure Details
@app.route("/api/brochure-data", methods=["POST"])
def save_data():
    try:
        data = request.json
        name, email, phone = data["name"], data["email"], data["phone"]

        conn = get_db_connection()
        cursor = conn.cursor()

        query = "INSERT INTO brochure (name, email, phone) VALUES (%s, %s, %s)"
        cursor.execute(query, (name, email, phone))
        conn.commit()

        cursor.close()
        conn.close()

        return jsonify({"message": "Data saved successfully!"}), 200
    except Exception as e:
        logger.error(f"Error saving brochure data: {e}")
        return jsonify({"error": str(e)}), 500

# Route to generate and download CSV file
@app.route("/api/fetch-brochure-entries/download-csv", methods=["GET"])
def download_csv():
    try:
        conn = get_db_connection()
        query = "SELECT id, name, email, phone, timestamp FROM brochure"
        df = pd.read_sql(query, conn)
        conn.close()

        csv_file = "form_data.csv"
        df.to_csv(csv_file, index=False)

        return send_file(csv_file, as_attachment=True, download_name="form_data.csv")

    except Exception as e:
        logger.error(f"Error generating CSV: {e}")
        return jsonify({"error": str(e)}), 500

# Error handlers
@app.errorhandler(404)
def not_found(error):
    return jsonify({'error': 'Endpoint not found'}), 404

@app.errorhandler(500)
def internal_error(error):
    return jsonify({'error': 'Internal server error'}), 500

if __name__ == '__main__':
    print("="*50)
    print("🚀 Starting Admin Panel Backend")
    print("="*50)
    print(f"Database: {db_config['host']}:{db_config['port']}/{db_config['database']}")
    print(f"Admin User: {ADMIN_CREDENTIALS['userId']}")
    print("="*50)
    print("Available endpoints:")
    print("  - Health Check: http://localhost:5000/health")
    print("  - Admin Login: http://localhost:5000/api/admin/login")
    print("  - Admin Data Insert: http://localhost:5000/api/admin/<table_name>")
    print("="*50)

    app.run(host="0.0.0.0", debug=True, port=5000)
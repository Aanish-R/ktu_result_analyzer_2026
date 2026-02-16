import os
import json
import uuid
from datetime import datetime
from flask import Flask, render_template, request, send_file, redirect, url_for, flash, session, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from utils.pdf_processor import process_pdf, generate_stats
from flask_mail import Mail, Message
from itsdangerous import URLSafeTimedSerializer
import pandas as pd
import shutil
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = 'uploads'
app.secret_key = os.getenv('FLASK_SECRET_KEY', 'default_secret_key_change_me')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///users.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message = None

# Mail Configuration (Example - Update with real SMTP)
app.config['MAIL_SERVER'] = 'smtp.gmail.com'
app.config['MAIL_PORT'] = 587
app.config['MAIL_USE_TLS'] = True
app.config['MAIL_USERNAME'] = os.getenv('MAIL_USERNAME')
app.config['MAIL_PASSWORD'] = os.getenv('MAIL_PASSWORD')
app.config['MAIL_DEFAULT_SENDER'] = os.getenv('MAIL_DEFAULT_SENDER')

mail = Mail(app)
s = URLSafeTimedSerializer(app.secret_key)

# Email Setup
mail = Mail(app)
s = URLSafeTimedSerializer(app.secret_key)

HISTORY_FILE = os.path.join(app.config['UPLOAD_FOLDER'], 'history.json')

# User Model
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=True) # Nullable for OAuth users
    name = db.Column(db.String(100), nullable=False)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# History Management Helpers
def load_history():
    if not os.path.exists(HISTORY_FILE):
        return []
    try:
        with open(HISTORY_FILE, 'r') as f:
            all_history = json.load(f)
            # Filter history by current user if logged in
            if current_user.is_authenticated:
                return [h for h in all_history if h.get('user_id') == current_user.id]
            return []
    except:
        return []

def save_history(history):
    all_history = []
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, 'r') as f:
                all_history = json.load(f)
        except:
            pass
    
    user_id = current_user.id if current_user.is_authenticated else None
    rest_history = [h for h in all_history if h.get('user_id') != user_id]
    
    for h in history:
        h['user_id'] = user_id
        
    all_history = history + rest_history
    
    with open(HISTORY_FILE, 'w') as f:
        json.dump(all_history, f, indent=4)

def add_to_history(filename, excel_filename):
    history = load_history()
    entry = {
        'id': str(uuid.uuid4()),
        'user_id': current_user.id,
        'filename': filename,
        'excel_filename': excel_filename,
        'date': datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }
    history.insert(0, entry)
    save_history(history)
    return entry

def delete_from_history(entry_id):
    all_history = []
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, 'r') as f:
                all_history = json.load(f)
        except:
            pass
            
    entry = next((item for item in all_history if item['id'] == entry_id and item.get('user_id') == current_user.id), None)
    
    if entry:
        excel_path = os.path.join(app.config['UPLOAD_FOLDER'], entry['excel_filename'])
        if os.path.exists(excel_path):
            os.remove(excel_path)
            
        # Also remove cached stats JSON
        stats_path = excel_path.replace('.xlsx', '.json')
        if os.path.exists(stats_path):
            os.remove(stats_path)
            
        all_history = [item for item in all_history if item['id'] != entry_id]
        with open(HISTORY_FILE, 'w') as f:
            json.dump(all_history, f, indent=4)

# Routes
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')
        user = User.query.filter_by(email=email).first()
        
        if user and user.password and check_password_hash(user.password, password):
            login_user(user)
            return redirect(url_for('index'))
        else:
            flash('Invalid email or password')
            
    return render_template('login.html')

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
        
    if request.method == 'POST':
        email = request.form.get('email')
        name = request.form.get('name')
        password = request.form.get('password')
        
        user_exists = User.query.filter_by(email=email).first()
        if user_exists:
            flash('Email already registered')
            return redirect(url_for('signup'))
            
        new_user = User(email=email, name=name, password=generate_password_hash(password))
        db.session.add(new_user)
        db.session.commit()
        
        login_user(new_user)
        return redirect(url_for('index'))
        
    return render_template('signup.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/')
@login_required
def index():
    history = load_history()
    return render_template('index.html', history=history, user=current_user, active_page='converter')

@app.route('/calculator')
@login_required
def calculator():
    return render_template('calculator.html', user=current_user, active_page='gpa')

@app.route('/history')
@login_required
def history_page():
    history = load_history()
    return render_template('history.html', history=history, user=current_user, active_page='history')

@app.route('/upload', methods=['POST'])
@login_required
def upload_file():
    if 'file' not in request.files:
        return jsonify({'status': 'error', 'message': 'No file part'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'status': 'error', 'message': 'No selected file'}), 400
    
    if file and file.filename.endswith('.pdf'):
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], f"temp_{current_user.id}_{file.filename}")
        file.save(filepath)
        
        df, stats, exam_title = process_pdf(filepath)
        
        if df is None:
            return jsonify({'status': 'error', 'message': 'No data found in PDF. Ensure it is a valid KTU Result PDF.'}), 400
            
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        excel_filename = f"user_{current_user.id}_analysis_{timestamp}.xlsx"
        excel_path = os.path.join(app.config['UPLOAD_FOLDER'], excel_filename)
        
        latest_year = df['Year'].max()

        with pd.ExcelWriter(excel_path, engine='xlsxwriter') as writer:
            workbook = writer.book
            
            # --- Professional Styles ---
            fmt_header_main = workbook.add_format({
                'bold': True, 'font_color': 'white', 'bg_color': '#9333EA', 'align': 'center', 'valign': 'vcenter', 'font_size': 14, 'border': 1
            })
            fmt_header_college = workbook.add_format({
                'bold': True, 'font_color': 'white', 'bg_color': '#22C55E', 'align': 'center', 'valign': 'vcenter', 'font_size': 11, 'border': 1
            })
            fmt_header_exam = workbook.add_format({
                'bold': True, 'font_color': 'black', 'bg_color': '#FACC15', 'align': 'center', 'valign': 'vcenter', 'font_size': 11, 'border': 1
            })
            fmt_header_sub = workbook.add_format({
                'bold': True, 'bg_color': '#10B981', 'align': 'center', 'valign': 'vcenter', 'font_size': 11, 'border': 1
            })
            fmt_section_orange = workbook.add_format({
                'bold': True, 'font_color': 'white', 'bg_color': '#F97316', 'border': 1, 'align': 'center', 'valign': 'vcenter', 'font_size': 10
            })
            fmt_table_header_blue = workbook.add_format({
                'bold': True, 'font_color': 'white', 'bg_color': '#1E3A8A', 'border': 1, 'align': 'center', 'valign': 'vcenter'
            })
            fmt_border = workbook.add_format({'border': 1, 'align': 'center'})
            fmt_percent = workbook.add_format({'border': 1, 'align': 'center', 'num_format': '0.00"%"', 'bold': True})
            fmt_total_row = workbook.add_format({'border': 1, 'align': 'center', 'bold': True, 'bg_color': '#E5E7EB'})
            fmt_total_row_percent = workbook.add_format({'border': 1, 'align': 'center', 'bold': True, 'bg_color': '#E5E7EB', 'num_format': '0.00"%"'})
            fmt_rank_header = workbook.add_format({
                'bold': True, 'font_color': 'white', 'bg_color': '#1E3A8A', 'border': 1, 'align': 'center'
            })
            fmt_stats_bar = workbook.add_format({
                'bold': True, 'bg_color': '#FEF3C7', 'align': 'center', 'valign': 'vcenter', 'font_size': 9, 'border': 1
            })
            fmt_note = workbook.add_format({
                'italic': True, 'font_color': '#EF4444', 'font_size': 9, 'align': 'left'
            })
            fmt_alt_row_1 = workbook.add_format({'bg_color': '#EFF6FF', 'border': 1, 'align': 'center'}) # Light Blue
            fmt_alt_row_2 = workbook.add_format({'bg_color': '#ECFDF5', 'border': 1, 'align': 'center'}) # Light Green
            fmt_value_gray = workbook.add_format({'bg_color': '#F3F4F6', 'border': 1, 'align': 'center', 'bold': True})
            fmt_percent_gray = workbook.add_format({'bg_color': '#F3F4F6', 'border': 1, 'align': 'center', 'bold': True, 'num_format': '0.00"%"'})

            # --- 1. OVERALL SUMMARY SHEET ---
            summary_sheet = workbook.add_worksheet('OVERALL SUMMARY')
            summary_sheet.merge_range('A1:G1', 'KTU RESULT ANALYSER - OVERALL SUMMARY REPORT', fmt_header_main)
            summary_sheet.merge_range('A2:G2', 'BASELIOS MATHEWS II COLLEGE OF ENGINEERING', fmt_header_college)
            summary_sheet.merge_range('A3:G3', exam_title, fmt_header_exam)
            
            # Overall Stats
            reg_df = df[df['Year'] == latest_year].copy()
            total_reg_students = reg_df['Register No'].nunique()
            
            global_passed_reg = 0
            if total_reg_students > 0:
                # Optimized: Group by student and check if any subject is a fail
                reg_df['is_fail'] = reg_df['Grade'].isin(['F', 'FE', 'Absent'])
                failed_students = reg_df.groupby('Register No')['is_fail'].any()
                global_passed_reg = int(total_reg_students - failed_students.sum())
            
            summary_sheet.merge_range('A5:E5', 'OVERALL STATISTICS - REGULAR STUDENTS ONLY', fmt_section_orange)
            
            summary_sheet.write('A6', 'Total Reg Students', fmt_border)
            summary_sheet.write('B6', total_reg_students, fmt_value_gray)
            summary_sheet.write('A7', 'Total Passed', fmt_border)
            summary_sheet.write('B7', global_passed_reg, fmt_value_gray)
            summary_sheet.write('A8', 'Total Failed', fmt_border)
            summary_sheet.write('B8', total_reg_students - global_passed_reg, fmt_value_gray)
            
            overall_pass_perc = (global_passed_reg / total_reg_students * 100) if total_reg_students > 0 else 0
            summary_sheet.write('A9', 'Overall Pass %', fmt_border)
            summary_sheet.write('B9', overall_pass_perc / 100, fmt_percent_gray)
            
            # Dept Wise Summary
            summary_sheet.merge_range('A11:E11', 'DEPARTMENT-WISE PERFORMANCE ANALYSIS', fmt_section_orange)
            summary_sheet.write('A12', 'Department Name', fmt_table_header_blue)
            summary_sheet.write('B12', 'Total Regular Students', fmt_table_header_blue)
            summary_sheet.write('C12', 'Total Pass', fmt_table_header_blue)
            summary_sheet.write('D12', 'Total Fail', fmt_table_header_blue)
            summary_sheet.write('E12', 'Pass Percentage', fmt_table_header_blue)
            
            row_idx = 12
            for dept in stats['departments']:
                dept_reg_df = reg_df[reg_df['Dept'] == dept]
                reg_count = dept_reg_df['Register No'].nunique()
                passed_count = 0
                if reg_count > 0:
                    # Optimized: Use the pre-calculated failed_students or calculate per dept
                    dept_failed = dept_reg_df.groupby('Register No')['is_fail'].any()
                    passed_count = int(reg_count - dept_failed.sum())
                
                pass_perc = (passed_count / reg_count * 100) if reg_count > 0 else 0
                summary_sheet.write(row_idx, 0, dept, fmt_border)
                summary_sheet.write(row_idx, 1, reg_count, fmt_border)
                summary_sheet.write(row_idx, 2, passed_count, fmt_border)
                summary_sheet.write(row_idx, 3, reg_count - passed_count, fmt_border)
                summary_sheet.write(row_idx, 4, pass_perc / 100, fmt_percent)
                row_idx += 1
            
            # Top/Bottom PERFORMING SUBJECTS
            subject_stats = []
            if not reg_df.empty:
                # Optimized: Vectorized subject stats calculation
                sub_group = reg_df.groupby(['Dept', 'Subject'])['Grade'].agg(
                    total='count',
                    fail=lambda x: x.isin(['F', 'FE', 'Absent']).sum()
                ).reset_index()
                sub_group['pass'] = sub_group['total'] - sub_group['fail']
                sub_group['pass_p'] = (sub_group['pass'] / sub_group['total'] * 100)
                
                for _, row in sub_group.iterrows():
                    subject_stats.append({
                        'code': row['Subject'], 'dept': row['Dept'], 'pass_p': row['pass_p'], 
                        'total': int(row['total']), 'pass': int(row['pass']), 'fail': int(row['fail'])
                    })
            
            # Sort for Top and Bottom
            subject_stats.sort(key=lambda x: (x['pass_p'], x['total']), reverse=True)
            top_5 = subject_stats[:5]
            bottom_5 = sorted(subject_stats, key=lambda x: (x['pass_p'], x['total']))[:5]
            
            # Write Top 5
            row_idx += 2
            summary_sheet.merge_range(row_idx, 0, row_idx, 6, 'TOP 5 PERFORMING SUBJECTS', fmt_section_orange)
            row_idx += 1
            headers = ['Rank', 'Subject Code', 'Department', 'Pass %', 'Total Students', 'Pass', 'Fail']
            for i, h in enumerate(headers):
                summary_sheet.write(row_idx, i, h, fmt_rank_header)
            row_idx += 1
            for i, item in enumerate(top_5):
                fmt_row = fmt_alt_row_1 if i % 2 == 0 else fmt_alt_row_2
                summary_sheet.write(row_idx, 0, i+1, fmt_row)
                summary_sheet.write(row_idx, 1, item['code'], fmt_row)
                summary_sheet.write(row_idx, 2, item['dept'], fmt_row)
                # Pass % needs dedicated format to keep percentage style
                fmt_pct_row = workbook.add_format({'bg_color': fmt_row.bg_color, 'border': 1, 'align': 'center', 'num_format': '0.00"%"'})
                summary_sheet.write(row_idx, 3, item['pass_p'] / 100, fmt_pct_row)
                summary_sheet.write(row_idx, 4, item['total'], fmt_row)
                summary_sheet.write(row_idx, 5, item['pass'], fmt_row)
                summary_sheet.write(row_idx, 6, item['fail'], fmt_row)
                row_idx += 1
                
            # Write Bottom 5
            row_idx += 2
            summary_sheet.merge_range(row_idx, 0, row_idx, 6, 'BOTTOM 5 PERFORMING SUBJECTS (NEEDS ATTENTION)', fmt_section_orange)
            row_idx += 1
            for i, h in enumerate(headers):
                summary_sheet.write(row_idx, i, h, fmt_rank_header)
            row_idx += 1
            for i, item in enumerate(bottom_5):
                fmt_row = fmt_alt_row_1 if i % 2 == 0 else fmt_alt_row_2
                summary_sheet.write(row_idx, 0, i+1, fmt_row)
                summary_sheet.write(row_idx, 1, item['code'], fmt_row)
                summary_sheet.write(row_idx, 2, item['dept'], fmt_row)
                fmt_pct_row = workbook.add_format({'bg_color': fmt_row.bg_color, 'border': 1, 'align': 'center', 'num_format': '0.00"%"'})
                summary_sheet.write(row_idx, 3, item['pass_p'] / 100, fmt_pct_row)
                summary_sheet.write(row_idx, 4, item['total'], fmt_row)
                summary_sheet.write(row_idx, 5, item['pass'], fmt_row)
                summary_sheet.write(row_idx, 6, item['fail'], fmt_row)
                row_idx += 1

            summary_sheet.set_column('A:B', 18)
            summary_sheet.set_column('C:G', 15)
            
            # --- 2. DEPARTMENT SHEETS ---
            for dept in stats['departments']:
                dept_df = df[df['Dept'] == dept]
                if dept_df.empty: continue
                
                pivot_df = dept_df.pivot_table(index='Register No', columns='Subject', values='Grade', aggfunc='first').fillna('-')
                pivot_df['Arrears'] = dept_df[dept_df['Grade'].isin(['F', 'FE', 'Absent'])].groupby('Register No').size()
                pivot_df['Arrears'] = pivot_df['Arrears'].fillna(0).astype(int)
                
                sheet_name = dept[:31]
                pivot_df.to_excel(writer, sheet_name=sheet_name, startrow=8)
                
                sheet = writer.sheets[sheet_name]
                col_count = len(pivot_df.columns)
                end_col = col_count
                
                sheet.merge_range(0, 0, 0, end_col, 'KTU RESULT ANALYSER', fmt_header_main)
                sheet.merge_range(1, 0, 1, end_col, 'BASELIOS MATHEWS II COLLEGE OF ENGINEERING', fmt_header_college)
                sheet.merge_range(2, 0, 2, end_col, exam_title, fmt_header_exam)
                sheet.merge_range(3, 0, 3, end_col, f"Department: {dept}", fmt_header_sub)
                
                dept_stats = stats['dept_summary'][dept]
                stats_str = f"📊 Total Students: {dept_stats['count']} | Regular Students: {dept_stats['regular']} | Backlog Students: {dept_stats['backlog']}"
                sheet.merge_range(4, 0, 4, end_col, stats_str, fmt_stats_bar)
                sheet.merge_range(5, 0, 5, end_col, "Note: Table shows ALL students, but performance & subject analysis is for REGULAR students only", fmt_note)
                
                # Write Headers
                sheet.write(8, 0, 'Register No', fmt_table_header_blue)
                for i, col in enumerate(pivot_df.columns):
                    sheet.write(8, i + 1, col, fmt_table_header_blue)
                
                # Set dynamic column widths
                sheet.set_column(0, 0, 15) # Register No
                for i, col in enumerate(pivot_df.columns):
                    width = max(len(str(col)) + 2, 8)
                    sheet.set_column(i + 1, i + 1, width)

                # Write individual student rows
                for r_idx, (reg_no, row_data) in enumerate(pivot_df.iterrows()):
                    row_num = 9 + r_idx
                    fmt_row = fmt_alt_row_1 if r_idx % 2 == 0 else fmt_alt_row_2
                    
                    # Register No
                    sheet.write(row_num, 0, reg_no, fmt_row)
                    
                    # Subject Grades & Arrears
                    for c_idx, val in enumerate(row_data):
                        sheet.write(row_num, c_idx + 1, val, fmt_row)

                # --- Performance Analysis - Regular Students Only ---
                reg_dept_df = dept_df[(dept_df['Year'] == latest_year)]
                start_analysis_row = 9 + len(pivot_df) + 2
                
                sheet.merge_range(start_analysis_row, 0, start_analysis_row, 3, "PERFORMANCE ANALYSIS - REGULAR STUDENTS ONLY", fmt_section_orange)
                
                # Initialize values
                passed_regular = 0
                total_reg = 0
                pass_perc = 0
                
                if not reg_dept_df.empty:
                    # Optimized: Use pre-calculated pass info
                    total_reg = reg_dept_df['Register No'].nunique()
                    reg_failed_students = reg_dept_df.groupby('Register No')['Grade'].apply(lambda x: x.isin(['F', 'FE', 'Absent']).any()).sum()
                    passed_regular = int(total_reg - reg_failed_students)
                    pass_perc = (passed_regular / total_reg * 100) if total_reg > 0 else 0
                
                # Write labels and values (even if 0)
                sheet.write(start_analysis_row + 1, 0, "Pass Percentage", fmt_border)
                sheet.write(start_analysis_row + 1, 1, pass_perc / 100, fmt_percent_gray)
                sheet.write(start_analysis_row + 2, 0, "Total Regular Students", fmt_border)
                sheet.write(start_analysis_row + 2, 1, total_reg, fmt_value_gray)
                sheet.write(start_analysis_row + 3, 0, "Total Passed", fmt_border)
                sheet.write(start_analysis_row + 3, 1, passed_regular, fmt_value_gray)
                sheet.write(start_analysis_row + 4, 0, "Total Failed", fmt_border)
                sheet.write(start_analysis_row + 4, 1, total_reg - passed_regular, fmt_value_gray)
                
                # --- Subject-Wise Analysis - Regular Students Only ---
                start_subject_row = start_analysis_row + 7
                sheet.merge_range(start_subject_row, 0, start_subject_row, 14, "SUBJECT-WISE ANALYSIS - REGULAR STUDENTS ONLY", fmt_section_orange)
                
                sub_headers = ['SubCode', 'Pass%', 'Pass', 'Fail', 'S', 'A+', 'A', 'B+', 'B', 'C+', 'C', 'D', 'P', 'F', 'FE']
                for i, h in enumerate(sub_headers):
                    sheet.write(start_subject_row + 1, i, h, fmt_table_header_blue)
                
                if not reg_dept_df.empty:
                    row_idx = start_subject_row + 2
                    
                    # Optimized: Grouped subject analysis
                    sub_analysis = reg_dept_df.groupby('Subject')['Grade'].agg(['count', lambda x: x.isin(['F', 'FE', 'Absent']).sum()]).reset_index()
                    sub_analysis.columns = ['Subject', 'total', 'fail']
                    sub_analysis['pass'] = sub_analysis['total'] - sub_analysis['fail']
                    sub_analysis['pass_p'] = (sub_analysis['pass'] / sub_analysis['total'] * 100)
                    
                    # Get grade distribution in one go
                    grade_dist = pd.crosstab(reg_dept_df['Subject'], reg_dept_df['Grade'])
                    grade_order = ['S', 'A+', 'A', 'B+', 'B', 'C+', 'C', 'D', 'P', 'F', 'FE']
                    
                    total_p = 0
                    total_f = 0
                    total_grades = {g: 0 for g in grade_order}
                    
                    for _, row in sub_analysis.iterrows():
                        sub = row['Subject']
                        passed, fail, count, p_perc = int(row['pass']), int(row['fail']), int(row['total']), row['pass_p']
                        
                        total_p += passed
                        total_f += fail
                        
                        sheet.write(row_idx, 0, sub, fmt_border)
                        sheet.write(row_idx, 1, p_perc / 100, fmt_percent)
                        sheet.write(row_idx, 2, passed, fmt_border)
                        sheet.write(row_idx, 3, fail, fmt_border)
                        
                        for i, g in enumerate(grade_order):
                            g_count = int(grade_dist.loc[sub, g]) if g in grade_dist.columns else 0
                            sheet.write(row_idx, 4 + i, g_count, fmt_border)
                            total_grades[g] += g_count
                        row_idx += 1
                    
                    # TOTAL Row
                    sheet.write(row_idx, 0, 'TOTAL', fmt_total_row)
                    total_all = total_p + total_f
                    t_pass_perc = (total_p / total_all * 100) if total_all > 0 else 0
                    sheet.write(row_idx, 1, t_pass_perc / 100, fmt_total_row_percent)
                    sheet.write(row_idx, 2, total_p, fmt_total_row)
                    sheet.write(row_idx, 3, total_f, fmt_total_row)
                    for i, g in enumerate(grade_order):
                        sheet.write(row_idx, 4 + i, total_grades[g], fmt_total_row)

            # --- 3. ALL DATA SHEET ---
            df.to_excel(writer, sheet_name='All Results', index=False)
        
        # Save stats JSON
        stats_filename = excel_filename.replace('.xlsx', '.json')
        stats_path = os.path.join(app.config['UPLOAD_FOLDER'], stats_filename)
        with open(stats_path, 'w') as f:
            json.dump(stats, f)
            
        entry = add_to_history(file.filename, excel_filename)
        
        # Latest copy
        shutil.copy2(excel_path, os.path.join(app.config['UPLOAD_FOLDER'], f'latest_{current_user.id}.xlsx'))
        shutil.copy2(stats_path, os.path.join(app.config['UPLOAD_FOLDER'], f'latest_{current_user.id}.json'))
        
        if os.path.exists(filepath):
            os.remove(filepath)
            
        return jsonify({
            'status': 'success',
            'redirect_url': url_for('view_analysis', entry_id=entry['id'])
        })
    
    return jsonify({'status': 'error', 'message': 'Invalid file format'}), 400

@app.route('/view/<entry_id>')
@login_required
def view_analysis(entry_id):
    history = load_history()
    entry = next((item for item in history if str(item['id']) == entry_id), None)
    
    if not entry:
        return "Analysis not found", 404
        
    excel_path = os.path.join(app.config['UPLOAD_FOLDER'], entry['excel_filename'])
    if not os.path.exists(excel_path):
        return "Excel file not found", 404
        
    try:
        # Try loading cached stats JSON first (very fast)
        stats_path = excel_path.replace('.xlsx', '.json')
        if os.path.exists(stats_path):
            with open(stats_path, 'r') as f:
                stats = json.load(f)
        else:
            # Fallback: Load from Excel (slow)
            df = pd.read_excel(excel_path, sheet_name='All Results')
            stats = generate_stats(df)
        
        return render_template('results.html', stats=stats, user=current_user, filename=entry['filename'])
    except Exception as e:
        print(f"Error loading historical analysis: {e}")
        return "Error loading analysis", 500

@app.route('/download')
@app.route('/download/<filename>')
@login_required
def download_file(filename=None):
    if filename:
        # Security check: Does this file belong to the user?
        history = load_history()
        if not any(h['excel_filename'] == filename for h in history):
            return "Access denied", 403
        path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    else:
        path = os.path.join(app.config['UPLOAD_FOLDER'], f'latest_{current_user.id}.xlsx')
        
    if os.path.exists(path):
        download_name = filename if filename else 'result_analysis.xlsx'
        return send_file(path, as_attachment=True, download_name=download_name)
    return "File not found", 404

@app.route('/delete/<entry_id>')
@login_required
def delete_entry(entry_id):
    delete_from_history(entry_id)
    return redirect(url_for('index'))

@app.route('/clear_history')
@login_required
def clear_all_history():
    history = load_history()
    for entry in history:
        excel_path = os.path.join(app.config['UPLOAD_FOLDER'], entry['excel_filename'])
        if os.path.exists(excel_path):
            os.remove(excel_path)
        
        # Also remove cached stats JSON
        stats_path = excel_path.replace('.xlsx', '.json')
        if os.path.exists(stats_path):
            os.remove(stats_path)
    
    # Save an empty list for this user (load_history already filters by user)
    save_history([])
    return redirect(url_for('index'))

@app.route('/forgot_password', methods=['GET', 'POST'])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    
    if request.method == 'POST':
        email = request.form.get('email')
        user = User.query.filter_by(email=email).first()
        
        if user:
            token = s.dumps(email, salt='password-reset-salt')
            reset_url = url_for('reset_password', token=token, _external=True)
            
            msg = Message('Password Reset Request',
                          recipients=[email])
            msg.body = f'''To reset your password, visit the following link:
{reset_url}

If you did not make this request then simply ignore this email and no changes will be made.
'''
            try:
                # For development, you can print the URL to the console if mail is not configured
                print(f"Reset URL: {reset_url}")
                mail.send(msg)
                flash('An email has been sent with instructions to reset your password.')
            except Exception as e:
                print(f"Error sending email: {e}")
                flash('An email has been sent with instructions to reset your password. (Dev: Check console for link)')
            
            return redirect(url_for('login'))
        else:
            flash('If an account exists with that email, a reset link will be sent.')
            return redirect(url_for('login'))
            
    return render_template('forgot_password.html')

@app.route('/reset_password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    try:
        email = s.loads(token, salt='password-reset-salt', max_age=3600)  # 1 hour expiry
    except:
        flash('The reset link is invalid or has expired.')
        return redirect(url_for('login'))
        
    if request.method == 'POST':
        password = request.form.get('password')
        user = User.query.filter_by(email=email).first()
        
        if user:
            user.password = generate_password_hash(password)
            db.session.commit()
            flash('Your password has been updated!')
            return redirect(url_for('login'))
        else:
            flash('User not found.')
            return redirect(url_for('login'))
            
    return render_template('reset_password.html', token=token)

# Create database tables and seed data
with app.app_context():
    db.create_all()
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    
    # Seed a default admin user for demonstration
    from werkzeug.security import generate_password_hash
    admin_email = "admin@ktu.edu"
    if not User.query.filter_by(email=admin_email).first():
        admin_user = User(
            email=admin_email,
            name="KTU Admin",
            password=generate_password_hash("admin123")
        )
        db.session.add(admin_user)
        db.session.commit()
        print(f"Demo admin account created: {admin_email}")

if __name__ == '__main__':
    app.run(debug=True, port=5000)

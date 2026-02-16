import fitz
import pandas as pd
import re

# Pre-compile regex for performance
REG_NO_PATTERN = re.compile(r'\b(([A-Z]{3,4})(\d{2})([A-Z]{2,3})(\d{3}))\b')
COURSE_PATTERN = re.compile(r'\b([A-Z]{2,4}\d{2,4})\(([\w\+]+)\)')

def process_pdf(pdf_path):
    student_records = {} # reg_no -> {'Year', 'Dept', 'Subjects': {sub: grade}}
    exam_title = "KTU Result Analysis"
    
    try:
        doc = fitz.open(pdf_path)
        
        # 1. Get Exam Title
        if len(doc) > 0:
            first_text = doc[0].get_text()
            title_match = re.search(r'([A-Z].*Exam.*20\d{2}.*)', first_text)
            if title_match:
                exam_title = title_match.group(1).strip()

        # 2. Extract full text
        full_text_list = []
        for page in doc:
            full_text_list.append(page.get_text())
            full_text_list.append("\n---PAGE_SEP---\n")
        full_text = "".join(full_text_list)
        
        # 3. Find all potential student ID starts
        matches = list(REG_NO_PATTERN.finditer(full_text))
        
        for i in range(len(matches)):
            match = matches[i]
            reg_no = match.group(1)
            year = f"20{match.group(3)}"
            dept = match.group(4)
            
            if reg_no not in student_records:
                student_records[reg_no] = {
                    'Year': year,
                    'Dept': dept,
                    'Subjects': {}
                }
            
            # Text chunk until next ID
            start_pos = match.start()
            end_pos = matches[i+1].start() if i+1 < len(matches) else len(full_text)
            chunk = full_text[start_pos:end_pos]
            
            # Find Courses
            courses = COURSE_PATTERN.findall(chunk)
            for sub, grade in courses:
                student_records[reg_no]['Subjects'][sub] = grade

        doc.close()
        
        # 4. Flatten dict into data list
        data = []
        for reg_no, info in student_records.items():
            if not info['Subjects']: continue
            
            for sub, grade in info['Subjects'].items():
                data.append({
                    'Register No': reg_no,
                    'Year': info['Year'],
                    'Dept': info['Dept'],
                    'Name': "", 
                    'Subject': sub,
                    'Grade': grade
                })

        df = pd.DataFrame(data)
        if df.empty: return None, None, exam_title
        
        stats = generate_stats(df)
        return df, stats, exam_title

    except Exception as e:
        print(f"Error processing PDF: {e}")
        return None, None, exam_title

def generate_stats(df):
    if df.empty: return {}
    latest_year = df['Year'].max()
    total_students = int(df['Register No'].nunique())
    regular_mask = df['Year'] == latest_year
    regular_students_count = int(df[regular_mask]['Register No'].nunique())
    
    df['is_fail'] = df['Grade'].isin(['F', 'FE', 'Absent'])
    total_fail = int(df['is_fail'].sum())
    total_pass = len(df) - total_fail

    stats = {
        'total_students': total_students,
        'regular_count': regular_students_count,
        'total_entries': len(df),
        'total_pass': total_pass,
        'total_fail': total_fail,
        'subjects': sorted(df['Subject'].unique().tolist()),
        'departments': sorted(df['Dept'].unique().tolist()),
        'dept_sub_stats': {},
        'dept_summary': {}
    }
    
    subj_grouped = df.groupby(['Dept', 'Year', 'Subject'])['is_fail'].agg(['sum', 'count']).reset_index()
    
    for _, row in subj_grouped.iterrows():
        dept, year, sub = row['Dept'], row['Year'], row['Subject']
        total, fail = int(row['count']), int(row['sum'])
        if dept not in stats['dept_sub_stats']: stats['dept_sub_stats'][dept] = {}
        if year not in stats['dept_sub_stats'][dept]: stats['dept_sub_stats'][dept][year] = {}
        stats['dept_sub_stats'][dept][year][sub] = {'pass': total-fail, 'fail': fail, 'total': total}

    dept_grouped = df.groupby('Dept')
    for dept, dept_df in dept_grouped:
        dept_total = int(dept_df['Register No'].nunique())
        dept_reg = int(dept_df[dept_df['Year'] == latest_year]['Register No'].nunique())
        stats['dept_summary'][dept] = {'count': dept_total, 'regular': dept_reg, 'backlog': dept_total - dept_reg, 'entries': len(dept_df)}
    return stats

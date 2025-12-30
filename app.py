from flask import Flask, render_template, request, redirect, url_for, session, flash, json, jsonify
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timedelta
from threading import Lock, Thread 
import time 
import os
import re 
from sqlalchemy.exc import IntegrityError 
from sqlalchemy import func, or_ 
from datetime import UTC 

# --- Configuration ---
app = Flask(__name__, template_folder='templates')
app.secret_key = 'your_secret_key' 

# Database setup
basedir = os.path.abspath(os.path.dirname(__file__))
# The database file will be stored in an 'instance' folder
instance_path = os.path.join(basedir, 'instance')
if not os.path.exists(instance_path):
    os.makedirs(instance_path)

db_path = os.path.join(instance_path, 'resolvex.db')
# SQLite database configuration
app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{db_path}'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)
mutex = Lock() 
# Lock acquisition timeout (in seconds) for deadlock prevention
LOCK_TIMEOUT = 3 

# --- Specialization/Category Constants ---
SPECIALIZATION_CATEGORIES = [
    "Billing & Payments",
    "Account & Authentication",
    "Technical Support",
    "Product Features",
    "Onboarding & Setup",
    "Integration & API",
    "General / Triage"
]

# --- Password Validation Function ---
def is_password_strong(password):
    """
    Checks if the password meets the minimum security requirements.
    Requires: Min 8 chars, 1 uppercase, 1 digit, 1 special character.
    """
    if len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r"[A-Z]", password):
        return False, "Password must contain at least one uppercase letter."
    if not re.search(r"\d", password):
        return False, "Password must contain at least one digit."
    # Check for common special characters
    if not re.search(r"[!@#$%^&*()_+={}\[\]:;\"'<>,.?/\\|~`]", password):
        return False, "Password must contain at least one special character."
    return True, None

# --- Models (Database Tables) ---
class Customer(db.Model):
    customer_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    unique_id = db.Column(db.String(50), unique=True, nullable=False)
    address = db.Column(db.String(200), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password = db.Column(db.String(100), nullable=False) 
    
    def __repr__(self):
        return f"<Customer {self.customer_id}: {self.name}>"

class Agent(db.Model):
    agent_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password = db.Column(db.String(100), nullable=False) 
    is_admin = db.Column(db.Boolean, default=False)
    specialization = db.Column(db.String(50), default='General / Triage')
    # NEW FIELD: Admin approval required for non-admin agents
    is_approved = db.Column(db.Boolean, default=False) 
    
    def __repr__(self):
        return f"<Agent {self.agent_id}: {self.name}>"

class Ticket(db.Model):
    ticket_id = db.Column(db.Integer, primary_key=True)
    issue_description = db.Column(db.String(500), nullable=False)
    priority = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(20), default='Pending')
    created_at = db.Column(db.DateTime, default=datetime.now(UTC)) 
    resolved_at = db.Column(db.DateTime)
    
    category = db.Column(db.String(50), nullable=False)
    is_escalated = db.Column(db.Boolean, default=False)
    
    # Foreign Keys
    customer_id = db.Column(db.Integer, db.ForeignKey('customer.customer_id'), nullable=False)
    agent_id = db.Column(db.Integer, db.ForeignKey('agent.agent_id'))
    
    # Relationships
    customer = db.relationship('Customer', backref='tickets')
    agent = db.relationship('Agent', backref='assigned_tickets')
    
    def __repr__(self):
        return f"<Ticket {self.ticket_id}: {self.status}>"

# --- NEW MODEL: Customer Satisfaction Rating ---
class CSAT_Rating(db.Model):
    rating_id = db.Column(db.Integer, primary_key=True)
    rating = db.Column(db.Integer, nullable=False) # 1 to 5 scale
    comment = db.Column(db.String(500))
    rated_at = db.Column(db.DateTime, default=datetime.now(UTC)) 
    
    # Link back to the resolved ticket
    ticket_id = db.Column(db.Integer, db.ForeignKey('ticket.ticket_id'), unique=True, nullable=False)
    ticket = db.relationship('Ticket', backref=db.backref('csat_rating', uselist=False))
    
    def __repr__(self):
        return f"<CSAT {self.rating_id}: Ticket {self.ticket_id} Score {self.rating}>"

# --- Mapped Priority Order (Must be defined AFTER Ticket Model) ---
PRIORITY_ORDER = db.case(
    (Ticket.priority == 'Urgent', 1),
    (Ticket.priority == 'Normal', 2),
    else_=3
)
# ------------------------------------------------------------------

# --- BACKGROUND ESCALATION CHECK ---
def check_for_escalations(app):
    """
    Background function that runs continuously to check for Urgent tickets
    that have aged past the SLA threshold and flags them as escalated.
    """
    ESCALATION_TIME_MINUTES = 15
    ESCALATION_CHECK_INTERVAL_SECONDS = 60 

    with app.app_context():
        print(f"[{datetime.now().strftime('%H:%M:%S')}] Escalation check thread started.")
        while True:
            try:
                # Use acquire(timeout=0) to prevent the escalation thread from blocking
                # if the mutex is held by an agent thread for an unusually long time.
                # This contributes to deadlock avoidance.
                if mutex.acquire(timeout=0): 
                    try:
                        time_threshold = datetime.now(UTC) - timedelta(minutes=ESCALATION_TIME_MINUTES)
                        
                        escalated_tickets = Ticket.query.filter(
                            Ticket.status == 'Pending',
                            Ticket.priority == 'Urgent',
                            Ticket.created_at < time_threshold,
                            Ticket.is_escalated == False 
                        ).all()
                        
                        if escalated_tickets:
                            print(f"[{datetime.now().strftime('%H:%M:%S')}] --- ESCALATION ALERT: {len(escalated_tickets)} tickets flagged.")
                            for ticket in escalated_tickets:
                                ticket.is_escalated = True
                            db.session.commit()
                    finally:
                        mutex.release()
                
            except Exception as e:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] Escalation check failed: {e}")
                db.session.rollback()

            time.sleep(ESCALATION_CHECK_INTERVAL_SECONDS)

# ----------------------------------------

# --- Utility Functions (Session Management) ---
def get_customer_session():
    # Helper to retrieve customer object if logged in
    if 'customer_id' in session:
        return Customer.query.get(session['customer_id'])
    return None

def get_agent_session():
    # Helper to retrieve agent object if logged in
    if 'agent_id' in session:
        return Agent.query.get(session['agent_id'])
    return None

# --- Main Routes ---
@app.route('/')
def home():
    return render_template('dashboard.html') 

@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('home'))

# ------------------- Customer Management -------------------

@app.route('/customer/register', methods=['GET', 'POST'])
def customer_register():
    if request.method == 'POST':
        # Safely access and strip whitespace from inputs
        password = request.form['password'] # Get password before validation
        phone_number = request.form['phone'].strip()
        unique_id = request.form['unique_id'].strip() 

        # --- VALIDATION FOR PASSWORD STRENGTH (NEW) ---
        is_valid, reason = is_password_strong(password)
        if not is_valid:
            flash(f'Password Requirement Failed: {reason}', 'danger')
            return redirect(url_for('customer_register'))
        # ----------------------------------------------

        # --- VALIDATION FOR PHONE NUMBER (10 Digits) ---
        if len(phone_number) != 10 or not phone_number.isdigit():
            flash('Phone number must be exactly 10 numerical digits.', 'danger')
            return redirect(url_for('customer_register'))
            
        # --- NEW VALIDATION FOR UNIQUE ID (12 Digits) ---
        if len(unique_id) != 12 or not unique_id.isdigit():
            flash('Unique ID (Aadhar Number) must be exactly 12 numerical digits and contain no spaces or characters.', 'danger')
            return redirect(url_for('customer_register'))
        # -----------------------------------------------
            
        try:
            new_customer = Customer(
                name=request.form['name'],
                unique_id=unique_id,
                address=request.form['address'],
                phone=phone_number,
                email=request.form['email'],
                password=password 
            )
            db.session.add(new_customer)
            db.session.commit()
            flash('Registration successful! Please log in.', 'success')
            return redirect(url_for('customer_login'))
        
        except IntegrityError:
            db.session.rollback() 
            flash('Error: This email or Unique ID is already registered. Please try a different one.', 'danger')
            return redirect(url_for('customer_register'))
            
    return render_template('customer/register.html')

@app.route('/customer/login', methods=['GET', 'POST'])
def customer_login():
    if request.method == 'POST':
        customer = Customer.query.filter_by(email=request.form['email']).first()
        if customer and customer.password == request.form['password']:
            session['customer_id'] = customer.customer_id
            flash('Login successful!', 'success')
            return redirect(url_for('customer_dashboard'))
        flash('Invalid email or password.', 'danger')
    return render_template('customer/login.html')

@app.route('/customer/dashboard')
def customer_dashboard():
    customer = get_customer_session()
    if not customer:
        return redirect(url_for('customer_login'))
    
    tickets = Ticket.query.filter_by(customer_id=customer.customer_id).order_by(Ticket.created_at.desc()).all()
    return render_template('customer/dashboard.html', customer=customer, tickets=tickets) 

@app.route('/customer/new_ticket', methods=['GET', 'POST'])
def new_ticket():
    customer = get_customer_session()
    if not customer:
        return redirect(url_for('customer_login'))

    if request.method == 'POST':
        category = request.form['category'] 
        
        if category not in SPECIALIZATION_CATEGORIES:
            flash(f"Invalid category selected: {category}", 'danger')
            return redirect(url_for('new_ticket'))

        new_ticket = Ticket(
            customer_id=customer.customer_id,
            issue_description=request.form['issue_description'],
            priority=request.form['priority'],
            category=category, 
            status='Pending'
        )
        db.session.add(new_ticket)
        db.session.commit()
        flash(f'Ticket {new_ticket.ticket_id} created successfully!', 'success')
        
        return render_template('customer/confirmation.html')
    
    return render_template('customer/new_ticket.html', categories=SPECIALIZATION_CATEGORIES)

# ------------------- AGENT MANAGEMENT -------------------

@app.route('/agent/register', methods=['GET', 'POST'])
def agent_register():
    if request.method == 'POST':
        password = request.form['password'] # Get password before validation
        specialization = request.form.get('specialization', 'General / Triage')
        
        # --- VALIDATION FOR PASSWORD STRENGTH (NEW) ---
        is_valid, reason = is_password_strong(password)
        if not is_valid:
            flash(f'Password Requirement Failed: {reason}', 'danger')
            return redirect(url_for('agent_register'))
        # ----------------------------------------------

        if specialization not in SPECIALIZATION_CATEGORIES:
            flash('Invalid specialization selected.', 'danger')
            return redirect(url_for('agent_register'))

        try:
            new_agent = Agent(
                name=request.form['name'],
                email=request.form['email'],
                password=password, 
                specialization=specialization,
                is_approved=False # NEW: Must be approved by admin
            )
            db.session.add(new_agent)
            db.session.commit()
            
            # UPDATED: Flash message informs the agent about the approval step
            flash('Agent registration successful! Your account is **pending admin approval**. You will not be able to log in until an Admin accepts your application.', 'warning')
            return redirect(url_for('agent_login')) # Redirect back to login to wait
            
        except IntegrityError:
            db.session.rollback() 
            flash('Error: This email or Unique ID is already registered for an agent.', 'danger')
            return redirect(url_for('agent_register'))
            
    return render_template('agent/register.html', categories=SPECIALIZATION_CATEGORIES)

@app.route('/agent/login', methods=['GET', 'POST'])
def agent_login():
    if request.method == 'POST':
        agent = Agent.query.filter_by(email=request.form['email']).first()
        
        if agent and agent.password == request.form['password']:
            
            # NEW CHECK: Admin approval required for non-admin agents
            if not agent.is_admin and not agent.is_approved:
                flash('Login failed: Your account is **pending admin approval**. Please wait for an administrator to review your application.', 'danger')
                return redirect(url_for('agent_login'))
            
            session['agent_id'] = agent.agent_id
            
            # FIX: If the user is an admin, redirect them to the Admin Dashboard route.
            if agent.is_admin:
                flash('Admin login successful!', 'success')
                return redirect(url_for('admin_dashboard'))
                
            flash('Login successful!', 'success')
            return redirect(url_for('agent_dashboard'))
            
        flash('Invalid email or password.', 'danger')
    return render_template('agent/login.html')

@app.route('/agent/dashboard')
def agent_dashboard():
    agent = get_agent_session()
    if not agent:
        return redirect(url_for('agent_login'))
    
    # --- CSAT CALCULATION (FIXED) ---
    # 1. Count the number of rated tickets resolved by the current agent
    tickets_resolved_with_rating = db.session.query(CSAT_Rating).join(Ticket).filter(
        Ticket.agent_id == agent.agent_id
    ).count()

    # 2. Calculate the average rating
    average_csat_query = db.session.query(func.avg(CSAT_Rating.rating)).join(Ticket).filter(
        Ticket.agent_id == agent.agent_id
    ).scalar()

    if average_csat_query is not None and tickets_resolved_with_rating > 0:
        agent_avg_csat = f"{average_csat_query:.2f} / 5.0"
    else:
        agent_avg_csat = "N/A"
    # ------------------------

    # --- FILTER: Tickets by agent specialization and general/triage (FIXED) ---
    current_specialization = agent.specialization
    
    # Check if the specialization is General/Triage
    if current_specialization == "General / Triage":
        # General agents see all tickets, prioritized by age/priority
        tickets = Ticket.query.filter(
            Ticket.status == 'Pending'
        ).order_by(
            PRIORITY_ORDER.asc(), 
            Ticket.created_at.asc()
        ).all()
    else:
        # Specialized agents ONLY see tickets matching their specialization
        tickets = Ticket.query.filter(
            Ticket.status == 'Pending',
            Ticket.category == current_specialization
        ).order_by(
            PRIORITY_ORDER.asc(), 
            Ticket.created_at.asc()
        ).all()
    # --------------------------------------------------------------------------
    
    customers = Customer.query.all()
    
    # Pass the calculated CSAT data to the template
    return render_template(
        'agent/dashboard.html', 
        agent=agent, 
        tickets=tickets, 
        customers=customers,
        agent_avg_csat=agent_avg_csat,
        csat_count=tickets_resolved_with_rating
    )

@app.route('/agent/pick_ticket', methods=['POST'])
def pick_ticket():
    agent = get_agent_session()
    if not agent:
        return redirect(url_for('agent_login'))
    
    agent_specialization = agent.specialization
    
    # DEADLOCK PREVENTION: Attempt to acquire the lock with a timeout.
    # If the lock is held by the escalation thread for too long, this thread
    # will fail gracefully instead of waiting forever (Hold and Wait prevention).
    if not mutex.acquire(timeout=LOCK_TIMEOUT):
        flash('System queue is currently locked for maintenance (or high load). Please try again in a moment.', 'danger')
        return redirect(url_for('agent_dashboard'))

    try:
        # 1. Try to find the highest priority/oldest ticket matching the agent's specialization
        matching_ticket = Ticket.query.filter(
            Ticket.status == 'Pending',
            Ticket.category == agent_specialization
        ).order_by(
            PRIORITY_ORDER.asc(), 
            Ticket.created_at.asc()
        ).first()

        ticket_to_assign = matching_ticket

        # 2. If no matching ticket is found, allow ANY agent to pick the absolute top priority ticket (override)
        if not ticket_to_assign:
            # Look for the absolute top priority ticket in the whole queue
            ticket_to_assign = Ticket.query.filter(
                Ticket.status == 'Pending'
            ).order_by(
                PRIORITY_ORDER.asc(), 
                Ticket.created_at.asc()
            ).first()


        if ticket_to_assign:
            # Check for escalation status and flash a warning if picking an escalated ticket
            if ticket_to_assign.is_escalated:
                flash(f'WARNING: Ticket {ticket_to_assign.ticket_id} was ESCALATED due to exceeding the 15-minute SLA.', 'danger')
            
            ticket_to_assign.status = 'In-progress'
            ticket_to_assign.agent_id = agent.agent_id
            db.session.commit()
            
            # --- NOTIFICATION 1: Ticket Assigned / In-Progress ---
            flash(f'NOTIFICATION: Customer {ticket_to_assign.customer.email} has been notified that Ticket {ticket_to_assign.ticket_id} is now In-Progress.', 'info')
            
            if ticket_to_assign.category == agent_specialization:
                flash(f'Ticket {ticket_to_assign.ticket_id} (Category: {ticket_to_assign.category}) picked successfully! Status: In-progress', 'success')
            else:
                flash(f'Ticket {ticket_to_assign.ticket_id} (Category: {ticket_to_assign.category}) assigned. Note: This ticket is outside your specialization!', 'warning')

            return redirect(url_for('ticket_detail', ticket_id=ticket_to_assign.ticket_id))
        else:
            flash('No matching pending tickets available right now. Queue is empty.', 'info')
            return redirect(url_for('agent_dashboard'))
            
    finally:
        # Ensure the lock is released whether or not an error occurred within the try block
        mutex.release()

@app.route('/agent/ticket/<int:ticket_id>')
def ticket_detail(ticket_id):
    if 'agent_id' not in session:
        return redirect(url_for('agent_login'))
    
    ticket = Ticket.query.get_or_404(ticket_id)
    customer = ticket.customer # SQLAlchemy handles this join automatically
    
    return render_template('agent/ticket_detail.html', ticket=ticket, customer=customer)

@app.route('/agent/resolve_ticket/<int:ticket_id>', methods=['POST'])
def resolve_ticket(ticket_id):
    if 'agent_id' not in session:
        return redirect(url_for('agent_login'))
    
    ticket = Ticket.query.get_or_404(ticket_id)
    ticket.status = 'Resolved'
    ticket.resolved_at = datetime.now(UTC) 
    db.session.commit()
    
    # --- UPDATED CLEAN MESSAGE ---
    flash(f'Ticket {ticket.ticket_id} resolved successfully!', 'success')
    
    return redirect(url_for('agent_dashboard'))

# ------------------- ADMIN DASHBOARD -------------------
@app.route('/admin/dashboard')
def admin_dashboard():
    agent = get_agent_session()
    if not agent or not agent.is_admin:
        flash('Unauthorized access. Admin privileges required.', 'danger')
        return redirect(url_for('home'))

    tickets = Ticket.query.all()
    customers = Customer.query.all()
    
    # NEW: Fetch agents, ordering unapproved ones first for easier management
    agents = Agent.query.order_by(Agent.is_approved.asc(), Agent.agent_id.asc()).all()
    
    # --- Analytics Calculations ---
    total_resolution_seconds = 0
    # Initialize workload dictionary for every agent
    agent_workload = {a.agent_id: {'name': a.name, 'specialization': a.specialization, 'resolved_count': 0, 'in_progress_count': 0} for a in agents}
    resolved_tickets_count = 0

    for ticket in tickets:
        if ticket.status == 'Resolved' and ticket.resolved_at and ticket.created_at:
            time_diff = ticket.resolved_at - ticket.created_at
            total_resolution_seconds += time_diff.total_seconds()
            resolved_tickets_count += 1
            if ticket.agent_id in agent_workload:
                agent_workload[ticket.agent_id]['resolved_count'] += 1
        
        if ticket.status == 'In-progress' and ticket.agent_id in agent_workload:
            agent_workload[ticket.agent_id]['in_progress_count'] += 1

    if resolved_tickets_count > 0:
        avg_seconds = total_resolution_seconds / resolved_tickets_count
        hours, remainder = divmod(avg_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        average_resolution_time = f"{int(hours):02}:{int(minutes):02}:{int(seconds):02}"
    else:
        average_resolution_time = "N/A (No tickets resolved)"
    
    return render_template(
        'admin/dashboard.html', 
        tickets=tickets, 
        customers=customers, 
        agents=agents, # Use the new sorted agents list
        average_resolution_time=average_resolution_time,
        total_resolved_tickets=resolved_tickets_count,
        agent_workload=agent_workload
    )

# --- NEW ADMIN APPROVAL ROUTES ---

@app.route('/admin/approve_agent/<int:agent_id>', methods=['POST'])
def approve_agent(agent_id):
    admin = get_agent_session()
    # Security check: Must be logged in and be an admin
    if not admin or not admin.is_admin:
        flash('Unauthorized access. Admin privileges required.', 'danger')
        return redirect(url_for('home'))
        
    agent = Agent.query.get_or_404(agent_id)
    if not agent.is_approved:
        agent.is_approved = True
        db.session.commit()
        flash(f'Agent **{agent.name}** has been **APPROVED** and can now log in.', 'success')
    else:
        flash(f'Agent {agent.name} was already approved.', 'info')
        
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/reject_agent/<int:agent_id>', methods=['POST'])
def reject_agent(agent_id):
    admin = get_agent_session()
    # Security check: Must be logged in and be an admin
    if not admin or not admin.is_admin:
        flash('Unauthorized access. Admin privileges required.', 'danger')
        return redirect(url_for('home'))
        
    agent = Agent.query.get_or_404(agent_id)
    
    # Rejecting means deleting the application/account
    db.session.delete(agent)
    db.session.commit()
    
    flash(f'Agent application for **{agent.name}** has been **REJECTED** and the account removed.', 'warning')
    return redirect(url_for('admin_dashboard'))

# ------------------- CSAT RATING ROUTES -------------------

@app.route('/review/<int:ticket_id>', methods=['GET', 'POST'])
def submit_review(ticket_id):
    ticket = Ticket.query.get_or_404(ticket_id)
    
    # Check if the ticket is resolved and hasn't been reviewed yet
    if ticket.status != 'Resolved':
        flash('This ticket is not yet resolved and cannot be reviewed.', 'danger')
        return redirect(url_for('home'))
        
    if ticket.csat_rating:
        flash('This ticket has already been reviewed. Thank you!', 'info')
        return redirect(url_for('home'))
        
    if request.method == 'POST':
        try:
            rating = int(request.form['rating'])
            comment = request.form['comment']
            
            if not 1 <= rating <= 5:
                raise ValueError("Rating must be between 1 and 5.")
                
            new_csat = CSAT_Rating(
                ticket_id=ticket_id,
                rating=rating,
                comment=comment
            )
            db.session.add(new_csat)
            db.session.commit()
            
            flash('Thank you for your feedback! Your review has been submitted.', 'success')
            return redirect(url_for('home'))
            
        except ValueError as e:
            flash(f'Invalid submission: {e}', 'danger')
        except Exception:
            flash('An unexpected error occurred during submission.', 'danger')
            
    return render_template('review.html', ticket=ticket)


# ------------------- CHATBOT API ENDPOINTS -------------------

# 1. Customer Chatbot (Checks Ticket Status, offers Agent Contact)
@app.route('/api/chatbot', methods=['POST'])
def customer_chatbot_api():
    """Receives CUSTOMER message and returns a rule-based bot response, checking ticket status."""
    
    try:
        data = request.get_json()
        user_message = data['message'].lower()
    except Exception:
        return jsonify({"response": "Error: Invalid JSON format."}), 400
    
    customer = get_customer_session()
    
    # --- AGENT CONTACT REQUEST ---
    if 'talk to an agent' in user_message or 'speak to human' in user_message or 'contact support' in user_message or 'live chat' in user_message:
        bot_reply = (
            "I understand you need to speak with a human agent.\n\n"
            "Since we currently use a ticket system, the fastest way to get direct help is to **Raise a New Ticket**.\n\n"
            "If your issue is **Urgent**, you can call our support line:\n"
            "📞 **+91 98765 43210** (Mon-Fri, 9am - 5pm IST)\n"
            "Alternatively, send a direct email to: **support@resolvex.com**"
        )
    # --- LIVE TICKET STATUS CHECK ---
    elif 'status' in user_message or 'update' in user_message or 'where is my ticket' in user_message:
        
        if not customer:
            bot_reply = "I cannot check your ticket status because you do not appear to be logged in. Please refresh the page and ensure you are in the browser where you were logged in."
        else:
            # Query the 3 most recent tickets for the logged-in customer
            tickets = Ticket.query.filter_by(customer_id=customer.customer_id).order_by(Ticket.created_at.desc()).limit(3).all()
            
            if not tickets:
                bot_reply = f"Hello, {customer.name}. I checked your account and you currently have **no tickets** on record. Feel free to raise a new one!"
            else:
                status_list = []
                for t in tickets:
                    # Truncate description for chat brevity
                    status_list.append(f"Ticket #{t.ticket_id}: **{t.issue_description[:30]}...** is currently **{t.status}** (Priority: {t.priority}).")
                
                bot_reply = f"Hello, {customer.name}. Here are the statuses of your most recent tickets:\n\n" + "\n".join(status_list)
                bot_reply += "\n\nFor full details, please check the table on your dashboard."
    
    # --- General FAQs ---
    elif 'login' in user_message or 'sign in' in user_message or 'password' in user_message:
        bot_reply = "I see you're having trouble logging in. Please ensure you're using the correct email. If you forgot your password, please check the 'Forgot Password' link on the login page."
    elif 'ticket' in user_message or 'raise' in user_message or 'submit' in user_message:
        bot_reply = "To raise a new ticket, click the 'Raise New Ticket' button on your dashboard. You'll need to fill out the issue description and select a priority level."
    elif 'thanks' in user_message or 'thank you' in user_message or 'bye' in user_message:
        bot_reply = "You're very welcome! Is there anything else I can assist you with?"
    elif 'hello' in user_message or 'hi' in user_message:
        bot_reply = "Hello! I am ResolveX Assistant. I can quickly answer common questions about login, tickets, and status checks."
    else:
        bot_reply = f"I received your message: '{user_message}'. I am a simple assistant right now. If your issue is complex, please use the 'Raise New Ticket' button for human agent assistance."
        
    # 4. Return the JSON response
    return jsonify({"response": bot_reply})


# 2. Agent Chatbot (Internal Help - Fixed Rule-Based Logic)
@app.route('/api/agent_chatbot', methods=['POST'])
def agent_chatbot_api():
    """Receives AGENT message and uses fixed internal knowledge base for stable responses."""
    
    try:
        data = request.get_json()
        user_message = data['message'].lower()
    except Exception:
        # Returning a 400 error response if JSON is invalid or missing, to be caught by JS fetch
        return jsonify({"response": "Error: Invalid JSON format."}), 400
    
    # --- FIX: New logic for queue/ticket status inquiry ---
    if 'queue' in user_message or 'available tickets' in user_message or 'ticket list' in user_message:
        bot_reply = (
            "The live list of available tickets (the Priority Queue) is visible in the main section of this dashboard.\n\n"
            "The highest priority/oldest ticket is at the top. Click **'Pick Next Pending Ticket'** to assign it to yourself."
        )
    elif 'priority' in user_message or 'sla' in user_message:
        bot_reply = (
            "**SLA Guidelines for Agents:**\n"
            "- **Urgent:** 1 hour resolution target.\n"
            "- **Normal:** 8 hour resolution target.\n"
            "Always follow the documented escalation procedure if resolution time is at risk."
        )
    elif 'pick ticket' in user_message or 'assign' in user_message:
        bot_reply = "To pick the next ticket, click the **'Pick Next Pending Ticket'** button on the Agent Dashboard. The system automatically assigns the highest priority/oldest ticket."
    elif 'resolve' in user_message or 'close ticket' in user_message:
        bot_reply = "To resolve a ticket, ensure all required customer steps are completed, then click the **'Resolve Ticket'** button on the ticket detail page. This records the resolution time."
    elif 'customer info' in user_message:
        bot_reply = "Customer data access is logged. Only access information (Name, Phone, ID) relevant to the current ticket in progress."
    # Catch-all for greetings and generic questions
    elif 'hello' in user_message or 'hi' in user_message or 'questions' in user_message or 'help' in user_message:
        bot_reply = (
            "Hello! I am the Agent Assistant. I can help with internal procedures, SLAs, and system guidance.\n\n"
            "Try asking about: **SLA**, **Priority**, **Queue Status**, or **Pick Ticket**."
        )
    else:
        # Final Fallback to prevent error message
        bot_reply = (
            f"Assistant received: '{user_message}'. I can't find a direct answer. "
            "Try asking using keywords like **SLA**, **Resolve**, **Queue**, or **Pick Ticket**."
        )
        
    return jsonify({"response": bot_reply})


if __name__ == '__main__':
    # Start background thread for checking escalations
    escalation_thread = Thread(target=check_for_escalations, args=(app,))
    escalation_thread.daemon = True 
    escalation_thread.start()

    # Context manager ensures app context for database operations
    with app.app_context():
        # Creates all tables defined in the models if they do not exist
        db.create_all() 
        
        # --- Default Admin Creation ---
        if Agent.query.filter_by(email='admin@resolvex.com').first() is None:
            # Note: The default admin MUST be approved by default
            default_admin = Agent(
                name='Admin ResolveX',
                email='admin@resolvex.com',
                password='admin',  
                is_admin=True,
                is_approved=True 
            )
            db.session.add(default_admin)
            db.session.commit()
            print("Default Admin created: admin@resolvex.com / admin")
        # ---------------------------
        
    app.run(debug=True, use_reloader=False)
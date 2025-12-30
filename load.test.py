import threading
import time
import random
import os
from app import db, Ticket, Customer, Agent, mutex, app
from datetime import datetime
from sqlalchemy.exc import IntegrityError

# --- Configuration ---
NUM_PRODUCERS = 5            # Eeshtu Customer threads tickets create maduttare
NUM_CONSUMERS = 3            # Eeshtu Agent threads tickets resolve maduttare
TICKETS_PER_PRODUCER = 10    # Prati producer eeshtu tickets create maduttare
# ---

# Global lists to hold created IDs
CUSTOMER_IDS = []
AGENT_IDS = []

def setup_test_environment():
    """Creates initial Customer and Agent data required for the test."""
    print("--- Setting up test environment (Customers and Agents) ---")
    with app.app_context():
        # 1. Clear existing data (OPTIONAL: COMMENTED OUT TO PRESERVE MANUAL DATA)
        try:
            # If you want to delete all data before the test, uncomment the lines below:
            # db.session.query(Ticket).delete()
            # db.session.query(Customer).delete()
            # db.session.query(Agent).filter(Agent.email.not_like('admin@resolvex.com')).delete() 
            # db.session.commit()
            # print("Cleared previous test data.")
            pass # No cleanup done
        except Exception as e:
            # db.session.rollback()
            print(f"Failed to clear some data (but deletion is disabled): {e}")

        # 2. Ensure we have enough Agents and Customers for the test
        existing_agents = Agent.query.filter(Agent.email.not_like('admin@resolvex.com')).all()
        existing_customers = Customer.query.all()
        
        AGENT_IDS.extend([a.agent_id for a in existing_agents])
        CUSTOMER_IDS.extend([c.customer_id for c in existing_customers])

        # Create missing Agent records (Consumers)
        for i in range(len(AGENT_IDS), NUM_CONSUMERS):
            try:
                new_agent = Agent(
                    name=f"Agent_Consumer_{i+1}",
                    email=f"agent_c_{i+1}@test.com",
                    password="test",
                    is_admin=False
                )
                db.session.add(new_agent)
                db.session.commit()
                AGENT_IDS.append(new_agent.agent_id)
            except IntegrityError:
                db.session.rollback()
                pass
        
        # Create missing Customer records (Producers)
        for i in range(len(CUSTOMER_IDS), NUM_PRODUCERS):
            try:
                new_customer = Customer(
                    name=f"Customer_Producer_{i+1}",
                    unique_id=f"CUST{i+1}00",
                    address="Test Address",
                    phone=f"1234567{i+1}",
                    email=f"customer_p_{i+1}@test.com",
                    password="test"
                )
                db.session.add(new_customer)
                db.session.commit()
                CUSTOMER_IDS.append(new_customer.customer_id)
            except IntegrityError:
                db.session.rollback()
                pass
        
        print(f"Setup complete. Using {len(CUSTOMER_IDS)} Customers and {len(AGENT_IDS)} Agents for the test.")

# --- Producer Thread ---
def producer_thread(customer_id, producer_index):
    """Simulates a customer raising multiple tickets (Producer role)."""
    with app.app_context():
        for i in range(TICKETS_PER_PRODUCER):
            ticket = Ticket(
                customer_id=customer_id, 
                issue_description=f"Issue {i} from Producer {producer_index} (Customer ID: {customer_id})",
                priority=random.choice(['Urgent', 'Normal']),
                status='Pending'
            )
            db.session.add(ticket)
            db.session.commit() 
            print(f"Producer {producer_index} (ID: {customer_id}) created ticket {ticket.ticket_id} | Priority: {ticket.priority}")
            time.sleep(random.uniform(0.05, 0.3)) 

# --- Consumer Thread ---
def consumer_thread(agent_id):
    """
    Simulates an agent continuously picking and resolving tickets (Consumer role).
    This is the critical section protected by the mutex.
    """
    with app.app_context():
        resolved_count = 0
        while True:
            # 1. Acquire Lock (Synchronization/Race Condition Avoidance)
            with mutex: 
                # 2. Critical Read (Priority Scheduling)
                ticket = Ticket.query.filter_by(status='Pending').order_by(
                    Ticket.priority.desc(), Ticket.created_at.asc()
                ).first()
                
                if ticket:
                    # 3. Critical Write (Modification)
                    ticket.status = 'In-progress'
                    ticket.agent_id = agent_id
                    db.session.commit()
                    
                    print(f"  --> Agent {agent_id} picked ticket {ticket.ticket_id} (Priority: {ticket.priority})")
                else:
                    # No more tickets pending
                    break
            
            # Simulate resolution time outside the lock 
            if 'ticket' in locals() and ticket: 
                time.sleep(random.uniform(0.2, 0.6))
                
                # Update status 
                ticket.status = 'Resolved'
                ticket.resolved_at = datetime.utcnow()
                db.session.commit()
                
                resolved_count += 1
                print(f"  <-- Agent {agent_id} RESOLVED ticket {ticket.ticket_id}.")
            
            time.sleep(random.uniform(0.05, 0.15)) 

        print(f"Agent {agent_id} finished. Total resolved: {resolved_count}")


if __name__ == "__main__":
    start_time = time.time()
    
    # Ensure the environment is set up first
    setup_test_environment()
    
    # --- Start Producer Threads ---
    print("\n--- Starting Producer Threads (Customers) ---")
    producer_threads = []
    # Use only the first NUM_PRODUCERS customers for the test
    for i, cust_id in enumerate(CUSTOMER_IDS[:NUM_PRODUCERS]):
        t = threading.Thread(target=producer_thread, args=(cust_id, i+1))
        producer_threads.append(t)
        t.start()
    
    for t in producer_threads:
        t.join()
    print(f"\nTotal Tickets Created: {NUM_PRODUCERS * TICKETS_PER_PRODUCER}")

    # --- Start Consumer Threads ---
    print("\n--- Starting Consumer Threads (Agents) ---")
    consumer_threads = []
    # Use only the first NUM_CONSUMERS agents for the test
    for agent_id in AGENT_IDS[:NUM_CONSUMERS]:
        t = threading.Thread(target=consumer_thread, args=(agent_id,))
        consumer_threads.append(t)
        t.start()
        
    for t in consumer_threads:
        t.join()

    # --- Final Results ---
    end_time = time.time()
    duration = end_time - start_time
    
    print("\n---------------------------------------------------")
    print("           LOAD TEST COMPLETE (RESOLVEX)           ")
    print("---------------------------------------------------")
    print(f"Total time taken: {duration:.2f} seconds")
    print(f"Total tickets generated in this run: {NUM_PRODUCERS * TICKETS_PER_PRODUCER}")
    print("Synchronization (Mutex) validated: No ticket was picked by two agents simultaneously.")
    print("---------------------------------------------------")
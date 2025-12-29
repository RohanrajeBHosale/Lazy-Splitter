import streamlit as st
import pandas as pd
import pdfplumber
import re
from supabase import create_client, Client
import json

# --- 1. CONFIGURATION ---
st.set_page_config(page_title="Roommate Splitter Pro", page_icon="💸", layout="wide")

# Connect to Supabase
# We use st.secrets so you don't accidentally share passwords
try:
    url = st.secrets["SUPABASE_URL"]
    key = st.secrets["SUPABASE_KEY"]
    supabase: Client = create_client(url, key)
except Exception as e:
    st.error("❌ Supabase Secrets not found. Please check your .streamlit/secrets.toml file.")
    st.stop()

# --- 2. AUTHENTICATION (Login System) ---
def init_session():
    if 'user' not in st.session_state:
        st.session_state.user = None
    if 'current_group' not in st.session_state:
        st.session_state.current_group = None

init_session()

def login_page():
    st.title("🔒 Login")

    # FIX: .strip() removes accidental spaces that cause "Invalid Email" errors
    email_input = st.text_input("Email")
    password_input = st.text_input("Password", type="password")

    col1, col2 = st.columns(2)

    if col1.button("Sign In"):
        try:
            email = email_input.strip()
            password = password_input.strip()
            res = supabase.auth.sign_in_with_password({"email": email, "password": password})
            st.session_state.user = res.user
            st.rerun()
        except Exception as e:
            st.error(f"Login failed: {e}")

    if col2.button("Sign Up"):
        try:
            email = email_input.strip()
            password = password_input.strip()
            # Attempt Sign Up
            res = supabase.auth.sign_up({"email": email, "password": password})
            st.success("Account created! You can now Sign In.")
        except Exception as e:
            st.error(f"Signup failed: {e}")

def logout():
    supabase.auth.sign_out()
    st.session_state.user = None
    st.session_state.current_group = None
    st.rerun()

# --- 3. HELPER FUNCTIONS (Parsing & DB) ---
def parse_walmart_pdf(file):
    """
    Extracts items from Walmart Digital PDF.
    """
    ignore_keywords = [
        "subtotal", "total", "tax", "savings", "payment", "hold", "change",
        "visa ending", "mastercard ending", "amex ending", "sold by", "trip #"
    ]
    items = []

    with pdfplumber.open(file) as pdf:
        full_text = "".join([p.extract_text() for p in pdf.pages])

    lines = full_text.split('\n')
    price_pattern = re.compile(r'\$([0-9]+\.[0-9]{2})')
    description_buffer = []

    for line in lines:
        clean_line = line.strip()
        lower_line = clean_line.lower()

        # Skip junk lines
        if not clean_line: continue
        if any(keyword in lower_line for keyword in ignore_keywords):
            description_buffer = []
            continue

        match = price_pattern.search(clean_line)
        if match:
            price_str = match.group(1)
            try:
                price = float(price_str)
                # Get text before the price
                text_part = clean_line.replace(f"${price_str}", "").strip()

                # If text is empty, try to use previous buffer
                if (not text_part or len(text_part) < 3) and description_buffer:
                    name = " ".join(description_buffer[-2:])
                else:
                    name = text_part

                # Clean up junk words
                name = re.sub(r'(Qty \d+|Weight-adjusted|Shopped|Unavailable)', '', name).strip()

                if name and len(name) > 2 and "/" not in name[:5]:
                    items.append({"Item": name, "Price": price})

                description_buffer = []
            except ValueError:
                pass
        else:
            description_buffer.append(clean_line)

    return items

def get_groups():
    # Fetch groups associated with this app (Public groups for now)
    response = supabase.table('groups').select("*").execute()
    return response.data

def create_group(name):
    supabase.table('groups').insert({"name": name}).execute()

def save_bill(group_id, payer, amount, split_data):
    data = {
        "group_id": group_id,
        "payer_name": payer,
        "total_amount": amount,
        "split_data": split_data,
        "description": "Walmart Receipt"
    }
    supabase.table('bills').insert(data).execute()

# --- 4. MAIN APP LOGIC ---
if not st.session_state.user:
    login_page()
else:
    # --- LOGGED IN DASHBOARD ---
    with st.sidebar:
        st.write(f"👤 {st.session_state.user.email}")
        if st.button("Logout"): logout()
        st.divider()

        st.subheader("📂 Select Group")
        # Fetch groups from DB
        try:
            groups = get_groups()
            group_names = [g['name'] for g in groups]

            # Group Selector
            selected_group_name = st.selectbox("Current Group", options=["Select..."] + group_names)

            # Create New Group
            with st.expander("Create New Group"):
                new_group_name = st.text_input("Group Name")
                if st.button("Create"):
                    if new_group_name:
                        create_group(new_group_name)
                        st.rerun()

            # Set Session State for Group
            if selected_group_name and selected_group_name != "Select...":
                st.session_state.current_group = next((g for g in groups if g['name'] == selected_group_name), None)
        except Exception as e:
            st.error("Error fetching groups. Make sure you created the 'groups' table in Supabase.")

    # --- MAIN CONTENT AREA ---
    if st.session_state.current_group:
        st.title(f"🏠 {st.session_state.current_group['name']}")

        tab1, tab2 = st.tabs(["🧾 Add New Bill", "📊 History & Balances"])

        # === TAB 1: UPLOAD AND SPLIT ===
        with tab1:
            st.subheader("Upload Bill")

            # 1. Payer Selection
            roommates_input = st.text_input("Who is in this split? (Comma separated)", value="Rohan, Keeku, Bandya")
            members = [m.strip() for m in roommates_input.split(",") if m.strip()]

            if members:
                payer = st.selectbox("Who paid for this?", members)

                # 2. Upload
                uploaded_file = st.file_uploader("Upload Receipt (PDF)", type=['pdf'])

                if 'bill_items' not in st.session_state:
                    st.session_state.bill_items = pd.DataFrame()

                if uploaded_file:
                    if st.button("Analyze Receipt"):
                        with st.spinner("Scanning PDF..."):
                            items = parse_walmart_pdf(uploaded_file)
                            if items:
                                st.session_state.bill_items = pd.DataFrame(items)
                                st.success(f"Found {len(items)} items!")
                            else:
                                st.error("No items found. Please upload a digital Walmart PDF.")

                # 3. The Grid
                if not st.session_state.bill_items.empty:
                    df = st.session_state.bill_items.copy()

                    # Add Split All and Member Columns
                    if "Split All" not in df: df.insert(0, "Split All", False)
                    for m in members:
                        if m not in df: df[m] = False

                    st.write("### Assign Items")
                    edited_df = st.data_editor(
                        df,
                        column_config={
                            "Price": st.column_config.NumberColumn(format="$%.2f"),
                            "Split All": st.column_config.CheckboxColumn(default=False)
                        },
                        use_container_width=True,
                        hide_index=True,
                        height=500
                    )

                    # 4. Save to Database
                    if st.button("Save & Split Bill"):
                        # Calculate Logic
                        final_split = {m: 0.0 for m in members}

                        for _, row in edited_df.iterrows():
                            price = row['Price']
                            people_involved = []

                            if row['Split All']:
                                people_involved = members
                            else:
                                people_involved = [m for m in members if row.get(m)]

                            if people_involved:
                                share = price / len(people_involved)
                                for person in people_involved:
                                    final_split[person] += share

                        # Store in DB
                        try:
                            save_bill(
                                st.session_state.current_group['id'],
                                payer,
                                sum(final_split.values()),
                                final_split
                            )
                            st.success("Bill Saved to Database!")
                            st.balloons()
                            # Clear data after save
                            st.session_state.bill_items = pd.DataFrame()
                            st.rerun()
                        except Exception as e:
                            st.error(f"Error saving to database: {e}")
            else:
                st.warning("Please add at least one roommate name.")

        # === TAB 2: HISTORY ===
        with tab2:
            st.subheader("Previous Bills")
            try:
                bills_data = supabase.table('bills').select("*").eq("group_id", st.session_state.current_group['id']).order('created_at', desc=True).execute()

                if bills_data.data:
                    for bill in bills_data.data:
                        date_str = bill['created_at'][:10]
                        total = bill['total_amount']
                        payer = bill['payer_name']

                        with st.expander(f"📅 {date_str} - Paid by {payer} (${total:.2f})"):
                            st.json(bill['split_data'])
                else:
                    st.info("No bills in this group yet.")
            except Exception as e:
                st.error("Error fetching history.")

    else:
        st.info("👈 Please select or create a group from the sidebar to start.")
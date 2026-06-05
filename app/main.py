from contextlib import asynccontextmanager
from typing import List
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import engine, Base, get_db
from app.models.user import User
from app.services.chat_service import ChatService

# Define lifespan event handler to initialize database schema automatically
@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI lifespan manager. Initializes tables on startup and disposes 
    the async engine on shutdown.
    """
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    await engine.dispose()

app = FastAPI(
    title="SessionCrypt",
    description="Secure per-session dynamic key generation and envelope-encrypted chat backend",
    version="1.0.0",
    lifespan=lifespan
)


# ==============================================================================
# REQUEST & RESPONSE SCHEMAS (Pydantic Models)
# ==============================================================================

class UserCreate(BaseModel):
    id: int
    username: str
    email: EmailStr

class UserResponse(BaseModel):
    id: int
    username: str
    email: EmailStr
    
    class Config:
        from_attributes = True

class SessionCreate(BaseModel):
    user1_id: int
    user2_id: int
    context_type: str = "DIRECT"

class SessionResponse(BaseModel):
    id: int
    user1_id: int
    user2_id: int
    context_type: str
    is_active: bool
    
    class Config:
        from_attributes = True

class MessageCreate(BaseModel):
    session_id: int
    sender_id: int
    text: str

class MessageResponse(BaseModel):
    id: int
    session_id: int
    sender_id: int
    recipient_id: int
    text: str  # Decrypted text returned to authenticated client
    read: bool
    
    class Config:
        from_attributes = True


# ==============================================================================
# API ENDPOINTS
# ==============================================================================

@app.get("/health", status_code=status.HTTP_200_OK)
async def health_check():
    """
    Standard health check endpoint.
    """
    return {"status": "healthy"}

@app.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(user_in: UserCreate, db: AsyncSession = Depends(get_db)):
    """
    Initializes a dummy user record for testing conversations.
    """
    # Check if user already exists
    stmt = select(User).where(
        (User.id == user_in.id) | 
        (User.username == user_in.username) | 
        (User.email == user_in.email)
    )
    result = await db.execute(stmt)
    if result.scalars().first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User with this ID, username, or email already exists."
        )
        
    db_user = User(id=user_in.id, username=user_in.username, email=user_in.email)
    db.add(db_user)
    await db.commit()
    await db.refresh(db_user)
    return db_user

@app.post("/sessions", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
async def get_or_create_session(session_in: SessionCreate, db: AsyncSession = Depends(get_db)):
    """
    Gets or creates a ChatSession between two users.
    Generates a unique envelope-encrypted chat key.
    """
    # Verify both users exist
    stmt = select(User).where(User.id.in_([session_in.user1_id, session_in.user2_id]))
    result = await db.execute(stmt)
    users = result.scalars().all()
    if len(users) < 2 and session_in.user1_id != session_in.user2_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or both participant users do not exist."
        )
        
    chat_session, created = await ChatService.get_or_create_session(
        db=db,
        user1_id=session_in.user1_id,
        user2_id=session_in.user2_id,
        context_type=session_in.context_type
    )
    return chat_session

@app.post("/messages", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def send_message(msg_in: MessageCreate, db: AsyncSession = Depends(get_db)):
    """
    Sends an encrypted message inside the session.
    """
    message = await ChatService.send_message(
        db=db,
        session_id=msg_in.session_id,
        sender_id=msg_in.sender_id,
        text=msg_in.text
    )
    return message

@app.get("/sessions/{session_id}/messages", response_model=List[MessageResponse])
async def get_session_messages(session_id: int, user_id: int, db: AsyncSession = Depends(get_db)):
    """
    Retrieves and transparently decrypts conversation history.
    """
    messages = await ChatService.get_messages(
        db=db,
        session_id=session_id,
        user_id=user_id
    )
    return messages

@app.delete("/messages/{message_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_message(message_id: int, user_id: int, db: AsyncSession = Depends(get_db)):
    """
    Soft-deletes a message for the specified user (hides from feed).
    """
    await ChatService.soft_delete_message(
        db=db,
        message_id=message_id,
        user_id=user_id
    )
    return

@app.post("/sessions/{session_id}/close", status_code=status.HTTP_200_OK)
async def close_session(session_id: int, db: AsyncSession = Depends(get_db)):
    """
    Closes a session, preventing further messages.
    """
    await ChatService.close_session(db=db, session_id=session_id)
    return {"status": "session closed"}


# ==============================================================================
# VISUAL ENCRYPTION INSPECTOR DASHBOARD & API
# ==============================================================================

@app.post("/api/inspector/seed", status_code=status.HTTP_201_CREATED)
async def seed_inspector_data(db: AsyncSession = Depends(get_db)):
    """
    Seeds demo users and a chat session for instant visual verification.
    """
    # 1. Create Alice, Bob, Charlie
    users_data = [
        {"id": 1, "username": "Alice", "email": "alice@crypt.com"},
        {"id": 2, "username": "Bob", "email": "bob@crypt.com"},
        {"id": 3, "username": "Charlie", "email": "charlie@crypt.com"}
    ]
    for u in users_data:
        stmt = select(User).where(User.id == u["id"])
        res = await db.execute(stmt)
        if not res.scalars().first():
            db_user = User(id=u["id"], username=u["username"], email=u["email"])
            db.add(db_user)
    
    await db.commit()
    
    # 2. Get or create session
    session, created = await ChatService.get_or_create_session(db, 1, 2, "DIRECT")
    
    # 3. Inject initial chat messages (event listeners transparently encrypt)
    if created:
        await ChatService.send_message(db, session.id, 1, "Hey Bob, I generated a unique session key for this room!")
        await ChatService.send_message(db, session.id, 2, "Awesome! The database admin only sees ciphertext now.")
        
    return {"status": "seeded", "session_id": session.id}

@app.get("/api/inspector/db")
async def get_raw_db_state(db: AsyncSession = Depends(get_db)):
    """
    Directly queries raw SQL tables to expose exact DB ciphertext to the frontend.
    """
    from sqlalchemy import text
    
    # Fetch raw users
    u_res = await db.execute(text("SELECT id, username, email FROM users"))
    users = [dict(r._mapping) for r in u_res.fetchall()]
    
    # Fetch raw sessions (exposing encrypted chat_key)
    s_res = await db.execute(text("SELECT id, user1_id, user2_id, context_type, is_active, chat_key FROM chat_sessions"))
    sessions = [dict(r._mapping) for r in s_res.fetchall()]
    
    # Fetch raw messages (exposing encrypted message text)
    m_res = await db.execute(text("SELECT id, session_id, sender_id, recipient_id, text, read, created_at FROM messages ORDER BY id ASC"))
    messages = [dict(r._mapping) for r in m_res.fetchall()]
    
    return {
        "users": users,
        "sessions": sessions,
        "messages": messages
    }

@app.get("/", response_class=HTMLResponse)
@app.get("/inspector", response_class=HTMLResponse)
async def serve_inspector_dashboard():
    """
    Serves a beautiful, interactive single-page dashboard displaying the chat client
    side-by-side with real-time raw database ciphertext values.
    """
    html_content = """
    <!DOCTYPE html>
    <html lang="en" class="h-full">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>SessionCrypt — Encryption Inspector</title>
        <!-- Tailwind CSS CDN -->
        <script src="https://cdn.tailwindcss.com"></script>
        <!-- Google Fonts (Outfit) -->
        <link href="https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;600;800&display=swap" rel="stylesheet">
        <style>
            body { font-family: 'Outfit', sans-serif; }
            .glass {
                background: rgba(15, 23, 42, 0.65);
                backdrop-filter: blur(12px);
                border: 1px solid rgba(255, 255, 255, 0.08);
            }
        </style>
    </head>
    <body class="h-full bg-slate-950 text-slate-100 flex flex-col overflow-hidden">
        <!-- Top Navigation -->
        <header class="w-full py-4 px-6 glass flex items-center justify-between shadow-2xl z-10">
            <div class="flex items-center gap-3">
                <div class="h-10 w-10 rounded-xl bg-gradient-to-tr from-purple-600 to-indigo-600 flex items-center justify-center font-bold text-lg text-white shadow-lg">
                    🔒
                </div>
                <div>
                    <h1 class="text-xl font-bold tracking-tight bg-gradient-to-r from-purple-400 to-indigo-300 bg-clip-text text-transparent">SessionCrypt</h1>
                    <p class="text-xs text-slate-400">Database-Level Envelope Encryption Protocol Demo</p>
                </div>
            </div>
            <button onclick="seedDemoData()" class="px-4 py-2 bg-gradient-to-r from-purple-600 to-indigo-600 hover:from-purple-500 hover:to-indigo-500 text-sm font-semibold rounded-lg shadow-md transition duration-200">
                ⚡ Seed Demo Data
            </button>
        </header>

        <!-- Main Body -->
        <main class="flex-1 flex overflow-hidden p-6 gap-6">
            <!-- Left Side: Interactive Chat Simulator -->
            <section class="w-1/2 flex flex-col glass rounded-2xl shadow-xl overflow-hidden">
                <div class="p-4 border-b border-white/5 flex items-center justify-between bg-white/5">
                    <div class="flex items-center gap-3">
                        <span class="h-2.5 w-2.5 rounded-full bg-green-500 animate-pulse"></span>
                        <h2 class="font-bold text-slate-200">Chat Simulator</h2>
                    </div>
                    <!-- Who are you selector -->
                    <div class="flex items-center gap-2">
                        <label class="text-xs text-slate-400">Act As:</label>
                        <select id="userSelector" onchange="loadChatFeed()" class="bg-slate-900 border border-white/10 rounded px-2 py-1 text-xs text-slate-200 focus:outline-none focus:border-purple-500">
                            <option value="1">Alice (ID: 1)</option>
                            <option value="2">Bob (ID: 2)</option>
                        </select>
                    </div>
                </div>

                <!-- Chat History Feed -->
                <div id="chatFeed" class="flex-1 p-6 overflow-y-auto space-y-4 bg-slate-900/50 flex flex-col justify-end">
                    <!-- Dynamic chat items appear here -->
                    <div class="text-center py-10 text-slate-500 text-sm">
                        No messages found. Click "Seed Demo Data" above to initialize a chat!
                    </div>
                </div>

                <!-- Chat Input Area -->
                <form onsubmit="sendMessage(event)" class="p-4 border-t border-white/5 bg-slate-900/40 flex gap-3">
                    <input id="messageInput" type="text" placeholder="Type a secure message..." required class="flex-1 bg-slate-900 border border-white/10 rounded-xl px-4 py-3 text-sm focus:outline-none focus:border-purple-500 text-slate-100 placeholder-slate-500">
                    <button type="submit" class="px-5 py-3 bg-purple-600 hover:bg-purple-500 rounded-xl text-sm font-semibold tracking-wide transition duration-150">
                        Send
                    </button>
                </form>
            </section>

            <!-- Right Side: Live SQL Database Inspector -->
            <section class="w-1/2 flex flex-col glass rounded-2xl shadow-xl overflow-hidden">
                <div class="p-4 border-b border-white/5 flex items-center justify-between bg-white/5">
                    <div class="flex items-center gap-2">
                        <span class="text-lg">📊</span>
                        <h2 class="font-bold text-slate-200">Raw Database Inspector</h2>
                    </div>
                    <div class="text-xs text-purple-400 font-mono animate-pulse">● Live polling DB every 1.5s</div>
                </div>

                <!-- Table Navigation Tabs -->
                <div class="flex border-b border-white/5 text-sm bg-slate-900/40">
                    <button onclick="switchTab('tab-messages')" id="btn-tab-messages" class="flex-1 py-3 text-center border-b-2 border-purple-500 font-semibold text-slate-200">
                        messages
                    </button>
                    <button onclick="switchTab('tab-sessions')" id="btn-tab-sessions" class="flex-1 py-3 text-center border-b-2 border-transparent text-slate-400 hover:text-slate-200 transition">
                        chat_sessions
                    </button>
                    <button onclick="switchTab('tab-users')" id="btn-tab-users" class="flex-1 py-3 text-center border-b-2 border-transparent text-slate-400 hover:text-slate-200 transition">
                        users
                    </button>
                </div>

                <!-- Table Content Containers -->
                <div class="flex-1 overflow-auto p-4 bg-slate-900/30">
                    <!-- Messages Table -->
                    <div id="tab-messages" class="tab-content block overflow-x-auto">
                        <table class="w-full text-left text-xs font-mono text-slate-300">
                            <thead>
                                <tr class="text-slate-500 uppercase tracking-wider border-b border-white/5">
                                    <th class="py-2 px-3">id</th>
                                    <th class="py-2 px-3">sender_id</th>
                                    <th class="py-2 px-3">text (Encrypted Ciphertext)</th>
                                </tr>
                            </thead>
                            <tbody id="db-messages-body">
                                <tr>
                                    <td colspan="3" class="py-6 text-center text-slate-500">No database records.</td>
                                </tr>
                            </tbody>
                        </table>
                    </div>

                    <!-- Sessions Table -->
                    <div id="tab-sessions" class="tab-content hidden overflow-x-auto">
                        <table class="w-full text-left text-xs font-mono text-slate-300">
                            <thead>
                                <tr class="text-slate-500 uppercase tracking-wider border-b border-white/5">
                                    <th class="py-2 px-3">id</th>
                                    <th class="py-2 px-3">participants</th>
                                    <th class="py-2 px-3">chat_key (KEK-Encrypted DEK)</th>
                                </tr>
                            </thead>
                            <tbody id="db-sessions-body">
                                <tr>
                                    <td colspan="3" class="py-6 text-center text-slate-500">No database records.</td>
                                </tr>
                            </tbody>
                        </table>
                    </div>

                    <!-- Users Table -->
                    <div id="tab-users" class="tab-content hidden overflow-x-auto">
                        <table class="w-full text-left text-xs font-mono text-slate-300">
                            <thead>
                                <tr class="text-slate-500 uppercase tracking-wider border-b border-white/5">
                                    <th class="py-2 px-3">id</th>
                                    <th class="py-2 px-3">username</th>
                                    <th class="py-2 px-3">email</th>
                                </tr>
                            </thead>
                            <tbody id="db-users-body">
                                <tr>
                                    <td colspan="3" class="py-6 text-center text-slate-500">No database records.</td>
                                </tr>
                            </tbody>
                        </table>
                    </div>
                </div>
            </section>
        </main>

        <script>
            let activeTab = 'tab-messages';
            let currentSessionId = null;

            async function seedDemoData() {
                try {
                    const res = await fetch('/api/inspector/seed', { method: 'POST' });
                    const data = await res.json();
                    currentSessionId = data.session_id;
                    await pollDatabase();
                    await loadChatFeed();
                } catch (err) {
                    console.error("Seeding failed: ", err);
                }
            }

            async function pollDatabase() {
                try {
                    const res = await fetch('/api/inspector/db');
                    const data = await res.json();
                    
                    // Render Users
                    const usersBody = document.getElementById('db-users-body');
                    if (data.users.length > 0) {
                        usersBody.innerHTML = data.users.map(u => `
                            <tr class="border-b border-white/5 hover:bg-white/5">
                                <td class="py-3 px-3 text-purple-400 font-semibold">${u.id}</td>
                                <td class="py-3 px-3 font-semibold text-slate-200">${u.username}</td>
                                <td class="py-3 px-3">${u.email}</td>
                            </tr>
                        `).join('');
                    }

                    // Render Sessions
                    const sessionsBody = document.getElementById('db-sessions-body');
                    if (data.sessions.length > 0) {
                        currentSessionId = data.sessions[0].id; // Assign first session as active
                        sessionsBody.innerHTML = data.sessions.map(s => `
                            <tr class="border-b border-white/5 hover:bg-white/5">
                                <td class="py-3 px-3 text-purple-400 font-semibold">${s.id}</td>
                                <td class="py-3 px-3 text-slate-200">${s.user1_id} <-> ${s.user2_id}</td>
                                <td class="py-3 px-3 text-emerald-400 break-all select-all font-mono">${s.chat_key || 'NULL'}</td>
                            </tr>
                        `).join('');
                    }

                    // Render Messages
                    const messagesBody = document.getElementById('db-messages-body');
                    if (data.messages.length > 0) {
                        messagesBody.innerHTML = data.messages.map(m => `
                            <tr class="border-b border-white/5 hover:bg-white/5">
                                <td class="py-3 px-3 text-purple-400">${m.id}</td>
                                <td class="py-3 px-3 text-slate-300">User ${m.sender_id}</td>
                                <td class="py-3 px-3 text-indigo-300 break-all select-all font-mono">${m.text}</td>
                            </tr>
                        `).reverse().join(''); // Reverse to show latest inserts at the top of table
                    }
                } catch (err) {
                    console.error("Polling database failed: ", err);
                }
            }

            async function loadChatFeed() {
                if (!currentSessionId) return;
                const activeUserId = document.getElementById('userSelector').value;
                try {
                    const res = await fetch(`/sessions/${currentSessionId}/messages?user_id=${activeUserId}`);
                    const messages = await res.json();
                    
                    const feed = document.getElementById('chatFeed');
                    if (messages.length === 0) {
                        feed.innerHTML = `<div class="text-center text-slate-500 text-sm">No messages. Send a message to start!</div>`;
                        return;
                    }
                    
                    feed.innerHTML = messages.map(m => {
                        const isMe = m.sender_id == activeUserId;
                        const bubbleClass = isMe 
                            ? 'bg-gradient-to-r from-purple-600 to-indigo-600 text-white rounded-br-none self-end' 
                            : 'bg-slate-800 text-slate-100 rounded-bl-none self-start';
                        const alignment = isMe ? 'justify-end' : 'justify-start';
                        const name = isMe ? 'You' : `Participant (User ${m.sender_id})`;
                        
                        return `
                            <div class="flex flex-col max-w-[70%] ${isMe ? 'self-end' : 'self-start'} space-y-1">
                                <span class="text-[10px] text-slate-500 px-2 ${isMe ? 'text-right' : 'text-left'}">${name}</span>
                                <div class="px-4 py-3 rounded-2xl text-sm shadow-md leading-relaxed ${bubbleClass}">
                                    ${m.text}
                                </div>
                            </div>
                        `;
                    }).join('');
                    
                    // Auto scroll to bottom
                    feed.scrollTop = feed.scrollHeight;
                } catch (err) {
                    console.error("Failed to load chat feed: ", err);
                }
            }

            async function sendMessage(event) {
                event.preventDefault();
                if (!currentSessionId) {
                    alert("Please seed the demo data first!");
                    return;
                }
                const activeUserId = parseInt(document.getElementById('userSelector').value);
                const input = document.getElementById('messageInput');
                const text = input.value;
                
                try {
                    const res = await fetch('/messages', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            session_id: currentSessionId,
                            sender_id: activeUserId,
                            text: text
                        })
                    });
                    
                    if (res.ok) {
                        input.value = '';
                        await pollDatabase();
                        await loadChatFeed();
                    }
                } catch (err) {
                    console.error("Sending failed: ", err);
                }
            }

            function switchTab(tabId) {
                document.querySelectorAll('.tab-content').forEach(el => el.classList.replace('block', 'hidden'));
                document.getElementById(tabId).classList.replace('hidden', 'block');
                
                // Toggle tab button states
                document.querySelectorAll('[id^="btn-tab-"]').forEach(btn => {
                    btn.classList.replace('border-purple-500', 'border-transparent');
                    btn.classList.replace('text-slate-200', 'text-slate-400');
                });
                
                const activeBtn = document.getElementById('btn-' + tabId);
                activeBtn.classList.replace('border-transparent', 'border-purple-500');
                activeBtn.classList.replace('text-slate-400', 'text-slate-200');
                activeTab = tabId;
            }

            // Startup Loop
            pollDatabase();
            setInterval(pollDatabase, 1500); // Poll database raw SQL values every 1.5 seconds
            setInterval(loadChatFeed, 2000);  // Poll feed messages every 2 seconds
        </script>
    </body>
    </html>
    """
    return html_content


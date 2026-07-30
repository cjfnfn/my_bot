import os
import sys
import telebot
from telebot import types
import requests
import time
import threading
import subprocess
import psutil
import re
import logging
import sqlite3
from datetime import datetime
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from flask import Flask


app = Flask(__name__)

@app.route('/')
def home():
    return "🤖 البوت شغال 😇🚀"

@app.route('/health')
def health_check():
    return "✅ Bot is healthy and running", 200

@app.route('/ping')
def ping():
    return "pong", 200

def run_flask():
    app.run(host='0.0.0.0', port=5000, debug=False)

bot_scripts = defaultdict(lambda: {'process': None, 'log_file': None, 'script_name': None, 'log_path': None, 'uploader': ''})
user_files = {}
lock = threading.Lock()
executor = ThreadPoolExecutor(max_workers=20)

BOT_TOKEN = "8275898471:AAGd4_m9zFX_laiUuDdMhE9P3cjZkmw_rmQ"
ADMIN_IDS = [7976296336]  
YOUR_USERNAME = "@MADRIDY_CR7"
bot = telebot.TeleBot(BOT_TOKEN)
banned_users = set()
user_chats = {}
active_chats = {}


REFERRAL_LIMIT_INCREASE = 1
DEFAULT_UPLOAD_LIMIT = 1


conn = sqlite3.connect('referral.db', check_same_thread=False)
c = conn.cursor()


c.execute('''CREATE TABLE IF NOT EXISTS users
             (user_id INTEGER PRIMARY KEY, username TEXT, join_date TEXT, upload_limit INTEGER DEFAULT 1, referrals_count INTEGER DEFAULT 0)''')

c.execute('''CREATE TABLE IF NOT EXISTS referrals
             (referral_id TEXT, referrer_id INTEGER, referee_id INTEGER, used INTEGER DEFAULT 0,
             UNIQUE(referee_id))''')

c.execute('''CREATE TABLE IF NOT EXISTS uploaded_files
             (id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER,
              file_name TEXT,
              upload_date TEXT,
              status TEXT DEFAULT 'active',
              original_file_name TEXT)''')

c.execute('''CREATE TABLE IF NOT EXISTS subscription_channels
             (id INTEGER PRIMARY KEY AUTOINCREMENT,
              channel_username TEXT,
              channel_id TEXT)''')

c.execute('''CREATE TABLE IF NOT EXISTS admins
             (user_id INTEGER PRIMARY KEY,
              username TEXT)''')

c.execute('''CREATE TABLE IF NOT EXISTS banned_users
             (user_id INTEGER PRIMARY KEY, username TEXT)''')

conn.commit()


def is_admin(user_id):
    with lock:
        c.execute("SELECT 1 FROM admins WHERE user_id = ?", (user_id,))
        return user_id in ADMIN_IDS or c.fetchone() is not None

def add_admin(user_id, username):
    with lock:
        c.execute("INSERT OR REPLACE INTO admins (user_id, username) VALUES (?, ?)", (user_id, username))
        conn.commit()

def remove_admin(user_id):
    with lock:
        c.execute("DELETE FROM admins WHERE user_id = ?", (user_id,))
        conn.commit()

def get_admins():
    with lock:
        c.execute("SELECT user_id, username FROM admins")
        return c.fetchall()

def get_upload_limit(user_id):
    with lock:
        c.execute("SELECT upload_limit FROM users WHERE user_id = ?", (user_id,))
        result = c.fetchone()
        return result[0] if result else DEFAULT_UPLOAD_LIMIT

def generate_referral_link(user_id):
    return f"https://t.me/{bot.get_me().username}?start=ref_{user_id}"

def process_referral(start_param, referee_id):
    try:
        if not start_param.startswith('ref_'):
            return False

        try:
            referrer_id = int(start_param.split('_')[1])
        except (IndexError, ValueError):
            return False

        if referee_id == referrer_id:
            bot.send_message(referee_id, "❌ لا يمكنك استخدام رابط الإحالة الخاص بك!")
            return False

        with lock:
            c.execute("SELECT 1 FROM referrals WHERE referee_id = ?", (referee_id,))
            if c.fetchone():
                bot.send_message(referee_id, "⚠️ لقد استخدمت رابط إحالة سابقاً!")
                return False

            c.execute("SELECT 1 FROM users WHERE user_id = ?", (referrer_id,))
            if not c.fetchone():
                bot.send_message(referee_id, "❌ المستخدم المحيل غير موجود!")
                return False

            c.execute("INSERT INTO referrals (referral_id, referrer_id, referee_id, used) VALUES (?, ?, ?, 1)",
                     (start_param, referrer_id, referee_id))

            c.execute("UPDATE users SET referrals_count = referrals_count + 1, upload_limit = upload_limit + ? WHERE user_id = ?",
                     (REFERRAL_LIMIT_INCREASE, referrer_id))

            c.execute("SELECT upload_limit FROM users WHERE user_id = ?", (referrer_id,))
            result = c.fetchone()
            new_limit = result[0] if result else DEFAULT_UPLOAD_LIMIT

            conn.commit()

            try:
                bot.send_message(
                    referrer_id,
                    f"🎉 تمت إحالة مستخدم جديد!\n📈 تم زيادة حد الرفع الخاص بك إلى {new_limit}"
                )
            except:
                pass

            return True

    except sqlite3.IntegrityError:
        bot.send_message(referee_id, "⚠️ لقد استخدمت رابط إحالة سابقاً!")
        return False
    except Exception as e:
        logging.error(f"Error in referral processing: {e}")
        return False

def get_code_preview(file_path, lines=200):
    try:
        preview_lines = []
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            for i, line in enumerate(f):
                if i >= lines:
                    break
                preview_lines.append(line)
        return ''.join(preview_lines)
    except Exception as e:
        logging.error(f"Error getting code preview: {e}")
        return "❌ تعذر قراءة الملف"


def get_subscription_channels():
    with lock:
        c.execute("SELECT channel_username, channel_id FROM subscription_channels")
        return c.fetchall()

def add_subscription_channel(channel_username, channel_id):
    with lock:
        c.execute("INSERT INTO subscription_channels (channel_username, channel_id) VALUES (?, ?)",
                 (channel_username, channel_id))
        conn.commit()

def remove_subscription_channel(channel_id):
    with lock:
        c.execute("DELETE FROM subscription_channels WHERE channel_id = ?", (channel_id,))
        conn.commit()

def check_subscription(user_id):
    try:
        channels = get_subscription_channels()

        if not channels:
            return True

        for channel_username, channel_id in channels:
            if channel_id:
                member_status = bot.get_chat_member(channel_id, user_id).status
                if member_status not in ['member', 'administrator', 'creator']:
                    return False
            elif channel_username:
                try:
                    chat = bot.get_chat(f"@{channel_username}")
                    member_status = bot.get_chat_member(chat.id, user_id).status
                    if member_status not in ['member', 'administrator', 'creator']:
                        return False
                except:
                    return False
        return True
    except Exception as e:
        logging.error(f"Error checking subscription: {e}")
        return False

def subscription_required(func):
    def wrapper(message):
        user_id = message.from_user.id

        if not check_subscription(user_id):
            channels = get_subscription_channels()
            if channels:
                markup = types.InlineKeyboardMarkup()
                for channel_username, channel_id in channels:
                    if channel_username:
                        channel_url = f"https://t.me/{channel_username}"
                    else:
                        try:
                            chat = bot.get_chat(channel_id)
                            if chat.username:
                                channel_url = f"https://t.me/{chat.username}"
                            else:
                                channel_url = f"https://t.me/c/{str(channel_id)[4:]}"
                        except:
                            channel_url = f"https://t.me/c/{str(channel_id)[4:]}"

                    channel_button = types.InlineKeyboardButton(f"الاشتراك في القناة 📢", url=channel_url)
                    markup.add(channel_button)

                check_button = types.InlineKeyboardButton("✅ تحقق من الاشتراك", callback_data='check_subscription', style='danger')
                markup.add(check_button)

                bot.send_message(
                    message.chat.id,
                    "طلب بسيط لاستخدام البوت: يجب الاشتراك في القنوات التالية 👇😄😉:\n\n"
                    "بعد الاشتراك، اضغط على زر التحقق أو اضغط /start",
                    reply_markup=markup
                )
            else:
                bot.send_message(message.chat.id, "❌ لم يتم تعيين قنوات اشتراك إجبارية. يرجى التواصل مع الأدمن.")
            return
        return func(message)
    return wrapper


def admin_control_panel():
    markup = types.InlineKeyboardMarkup(row_width=2)

    broadcast_text = types.InlineKeyboardButton("📢 إذاعة نصية", callback_data='broadcast_text', style='danger')
    broadcast_media = types.InlineKeyboardButton("🖼 إذاعة بالوسائط", callback_data='broadcast_media', style='danger')
    user_stats = types.InlineKeyboardButton("📊 إحصائيات المستخدمين", callback_data='user_stats', style='danger')
    ban_user = types.InlineKeyboardButton("⛔ حظر مستخدم", callback_data='ban_user', style='danger')
    unban_user = types.InlineKeyboardButton("✅ فك حظر", callback_data='unban_user', style='success')
    set_limit = types.InlineKeyboardButton("🔄 تعديل الحدود", callback_data='set_limit', style='danger')
    reset_limits = types.InlineKeyboardButton("🔄 تصفير الحدود", callback_data='reset_limits', style='success')
    add_channel = types.InlineKeyboardButton("📢 إضافة قناة اشتراك", callback_data='add_channel', style='success')
    remove_channel = types.InlineKeyboardButton("❌ إزالة قناة اشتراك", callback_data='remove_channel', style='primary')
    list_channels = types.InlineKeyboardButton("📡 عرض القنوات الحالية", callback_data='list_channels', style='success')
    view_scripts = types.InlineKeyboardButton("📂 عرض البوتات النشطة", callback_data='view_scripts', style='success')
    add_admin_btn = types.InlineKeyboardButton("➕ إضافة أدمن", callback_data='add_admin', style='success')
    remove_admin_btn = types.InlineKeyboardButton("➖ إزالة أدمن", callback_data='remove_admin', style='primary')
    list_admins_btn = types.InlineKeyboardButton("👥 عرض الأدمن", callback_data='list_admins', style='success')

    markup.add(broadcast_text, broadcast_media)
    markup.add(user_stats, ban_user, unban_user)
    markup.add(set_limit, reset_limits)
    markup.add(add_channel, remove_channel, list_channels)
    markup.add(view_scripts)
    markup.add(add_admin_btn, remove_admin_btn, list_admins_btn)

    return markup


bot.remove_webhook()

uploaded_files_dir = "uploaded_files"
if not os.path.exists(uploaded_files_dir):
    os.makedirs(uploaded_files_dir)

def save_chat_id(chat_id):
    if chat_id not in user_chats:
        user_chats[chat_id] = True

@bot.message_handler(commands=['start'])
def start_handler(message):
    try:
        user_id = message.from_user.id
        username = message.from_user.username or ""

        if not check_subscription(user_id):
            channels = get_subscription_channels()
            if channels:
                markup = types.InlineKeyboardMarkup()
                for channel_username, channel_id in channels:
                    if channel_username:
                        channel_url = f"https://t.me/{channel_username}"
                    else:
                        try:
                            chat = bot.get_chat(channel_id)
                            if chat.username:
                                channel_url = f"https://t.me/{chat.username}"
                            else:
                                channel_url = f"https://t.me/c/{str(channel_id)[4:]}"
                        except:
                            channel_url = f"https://t.me/c/{str(channel_id)[4:]}"

                    channel_button = types.InlineKeyboardButton(f"الاشتراك في القناة 📢", url=channel_url)
                    markup.add(channel_button)

                check_button = types.InlineKeyboardButton("✅ تحقق من الاشتراك", callback_data='check_subscription', style='danger')
                markup.add(check_button)

                bot.send_message(
                    message.chat.id,
                    "طلب بسيط لاستخدام البوت: يجب الاشتراك في القنوات التالية 👇😄😉:\n\n"
                    "بعد الاشتراك، اضغط على زر التحقق أو اضغط /start",
                    reply_markup=markup
                )
            else:
                bot.send_message(message.chat.id, "❌ لم يتم تعيين قنوات اشتراك إجبارية. يرجى التواصل مع الأدمن.")
            return

        referral_processed = False
        if len(message.text.split()) > 1:
            start_param = message.text.split()[1]
            if start_param.startswith('ref_'):
                referral_processed = process_referral(start_param, user_id)

        with lock:
            c.execute("INSERT OR IGNORE INTO users (user_id, username, join_date) VALUES (?, ?, ?)",
                     (user_id, username, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
            conn.commit()

        start(message, referral_processed)
    except Exception as e:
        logging.error(f"Error in start handler: {e}")
        bot.send_message(message.chat.id, "❌ حدث خطأ أثناء معالجة طلبك. يرجى المحاولة لاحقاً.")

def start(message, referral_processed=False):
    save_chat_id(message.chat.id)

    with lock:
        c.execute("SELECT username FROM banned_users WHERE user_id = ?", (message.from_user.id,))
        if c.fetchone() or message.from_user.username in banned_users:
            bot.send_message(message.chat.id, "⁉️ تم حظرك من البوت. تواصل مع المطور @AR_FTUG")
            return

    user_id = message.from_user.id
    username = message.from_user.username or ""

    with lock:
        c.execute("SELECT upload_limit FROM users WHERE user_id = ?", (user_id,))
        result = c.fetchone()
        upload_limit = result[0] if result else DEFAULT_UPLOAD_LIMIT

    if user_id not in bot_scripts:
        bot_scripts[user_id] = {
            'process': None,
            'log_file': None,
            'script_name': None,
            'log_path': None,
            'uploader': username
        }

    markup = types.InlineKeyboardMarkup()
    upload_button = types.InlineKeyboardButton("📁 - رفع ملف", callback_data='upload', style='success')
    stop_all_button = types.InlineKeyboardButton("🛑 - ايقاف جميع بوتاتي النشطة", callback_data='stop_all_bots', style='danger')
    developer_button = types.InlineKeyboardButton("📡 - قناة المطور",url='https://t.me/TTTUUOPL.', style='primary')
    speed_button = types.InlineKeyboardButton("⚡ - سرعة البوت", callback_data='speed', style='success')
    commands_button = types.InlineKeyboardButton("📘 - حول البوت", callback_data='commands', style='success')
    contact_button = types.InlineKeyboardButton('💬 - الدعم الفني', url=f'https://t.me/AR_FTUG', style='danger')
    download_button = types.InlineKeyboardButton("🛠 - تثبيت مكتبة", callback_data='download_lib', style='success')
    referral_button = types.InlineKeyboardButton("🎯 - زيادة حد الرفع", callback_data='get_referral', style='success')

    if is_admin(message.from_user.id):
        control_button = types.InlineKeyboardButton("⚙️ - لوحة التحكم", callback_data='admin_control', style='success')
        markup.add(control_button)

    markup.add(upload_button)
    markup.add(stop_all_button)
    markup.add(speed_button, developer_button)
    markup.add(contact_button, commands_button)
    markup.add(download_button)
    markup.add(referral_button)

    referral_message = ""
    if referral_processed:
        referral_message = "\n\n🎉 تمت معالجة رابط الإحالة بنجاح! تم زيادة حد الرفع للمستخدم الذي أحالك."

    bot.send_message(
        message.chat.id,
        f"⚙️ مرحباً بك {message.from_user.first_name} في بوت رفع وتشغيل ملفات بايثون!\n\n"
        f"📊 الحد الحالي للرفع: {upload_limit} ملف\n"
        f"{referral_message}\n\n"
        "✨ الميزات المتاحة:\n"
        "• تشغيل الملفات على سيرفر خاص وآمن\n"
        "• عرض النتائج مباشرة بعد التنفيذ\n"
        "• سهولة في رفع وتشغيل الملفات\n"
        "• تواصل مباشر مع المطور لأي استفسار\n\n"
        "👇 اختر من الأزرار أدناه للبدء:",
        reply_markup=markup
    )


def send_script_log(user_id, script_name, log_file_path):
    try:
        if not os.path.exists(log_file_path):
            bot.send_message(user_id, f"❌ لا يوجد ملف سجل لـ {script_name}.")
            return

        with open(log_file_path, 'r', encoding='utf-8', errors='ignore') as log_file:
            full_content = log_file.read()

            if not full_content:
                bot.send_message(user_id, f"📄 سجلات {script_name} فارغة حالياً.")
                return

            if len(full_content) > 3000:
                parts = [full_content[i:i+3000] for i in range(0, len(full_content), 3000)]
                for i, part in enumerate(parts):
                    bot.send_message(
                        user_id,
                        f"📄 **سجلات {script_name} (الجزء {i+1}/{len(parts)})**\n\n"
                        f"```\n{part}\n```",
                        parse_mode='Markdown'
                    )
            else:
                bot.send_message(
                    user_id,
                    f"📄 **سجلات {script_name}**\n\n"
                    f"```\n{full_content}\n```",
                    parse_mode='Markdown'
                )
    except Exception as e:
        logging.error(f"Error sending script log to user {user_id}: {e}")
        bot.send_message(user_id, f"❌ حدث خطأ أثناء قراءة سجلات {script_name}: {e}")


def install_and_run_uploaded_file(script_path, user_id, original_file_name):
    try:
        current_script_info = bot_scripts.get(user_id)
        if current_script_info and current_script_info.get('process') and \
           psutil.pid_exists(current_script_info['process'].pid):
            stop_bot(user_id)
            bot.send_message(user_id, f"⚠️ تم إيقاف الملف السابق قبل تشغيل الملف الجديد.")

        user_script_dir = os.path.dirname(script_path)
        if not os.path.exists(user_script_dir):
            os.makedirs(user_script_dir)

        log_file_path = os.path.join(user_script_dir, f"{original_file_name}.log")

        requirements_path = os.path.join(user_script_dir, "requirements.txt")
        if os.path.exists(requirements_path):
            bot.send_message(user_id, f"🛠 جاري تثبيت المكتبات من requirements.txt لـ {original_file_name}...")
            req_log_path = os.path.join(user_script_dir, f"{original_file_name}_requirements.log")
            try:
                with open(req_log_path, "w") as req_log:
                    # إزالة --user و --break-system-packages لأنها لا تعمل على Render
                    process = subprocess.run(
                        [sys.executable, '-m', 'pip', 'install', '-r', requirements_path],
                        stdout=req_log,
                        stderr=req_log,
                        timeout=300  # 5 دقائق مهلة
                    )
                if process.returncode == 0:
                    bot.send_message(user_id, f"✅ تم تثبيت المكتبات لـ {original_file_name}.")
                else:
                    bot.send_message(user_id, f"⚠️ حدثت مشاكل أثناء تثبيت بعض المكتبات لـ {original_file_name}. قد يعمل البوت بشكل جزئي.")
            except subprocess.TimeoutExpired:
                bot.send_message(user_id, f"⏰ انتهت المهلة أثناء تثبيت مكتبات {original_file_name}. قد لا تعمل بعض الوظائف.")
            except Exception as e:
                bot.send_message(user_id, f"⚠️ فشل في تثبيت مكتبات {original_file_name}: {str(e)}")

        log_file = open(log_file_path, "w")
        p = subprocess.Popen(
            [sys.executable, script_path],
            stdout=log_file,
            stderr=log_file
        )

        with lock:
            bot_scripts[user_id] = {
                'process': p,
                'log_file': log_file,
                'script_name': original_file_name,
                'log_path': log_file_path,
                'uploader': bot_scripts[user_id].get('uploader', '')
            }

        bot.send_message(user_id, f"✅ تم تشغيل {original_file_name} بنجاح. يمكنك عرض السجلات باستخدام الزر.")
    except Exception as e:
        logging.error(f"Error running script for user {user_id}: {e}")
        bot.send_message(user_id, f"❌ حدث خطأ أثناء تشغيل الملف: {e}")

def stop_bot(user_id, delete=False):
    try:
        script_info = bot_scripts.get(user_id)
        if not script_info or not script_info.get('script_name'):
            return "❌ لا يوجد ملف نشط لإيقافه"

        script_name = script_info['script_name']
        user_script_dir = os.path.join(uploaded_files_dir, str(user_id))
        script_path = os.path.join(user_script_dir, script_name)
        log_file_path = script_info.get('log_path')

        if script_info.get('process') and psutil.pid_exists(script_info['process'].pid):
            parent = psutil.Process(script_info['process'].pid)
            for child in parent.children(recursive=True):
                child.terminate()
            parent.terminate()

            if script_info.get('log_file'):
                script_info['log_file'].close()

            with lock:
                bot_scripts[user_id] = {
                    'process': None,
                    'log_file': None,
                    'script_name': None,
                    'log_path': None,
                    'uploader': script_info.get('uploader', '')
                }

            if delete:
                if os.path.exists(script_path):
                    os.remove(script_path)
                if log_file_path and os.path.exists(log_file_path):
                    os.remove(log_file_path)

                req_log_path = os.path.join(user_script_dir, f"{script_name}_requirements.log")
                if os.path.exists(req_log_path):
                    os.remove(req_log_path)

                if os.path.exists(user_script_dir) and not os.listdir(user_script_dir):
                    os.rmdir(user_script_dir)

                with lock:
                    c.execute("UPDATE uploaded_files SET status = 'deleted' WHERE user_id = ? AND original_file_name = ?", (user_id, script_name))
                    conn.commit()
                return f"✅ تم حذف {script_name} من الاستضافة"
            else:
                return f"✅ تم إيقاف {script_name} بنجاح"
        else:
            return f"⚠️ عملية {script_name} غير موجودة أو أنها قد توقفت بالفعل"
    except psutil.NoSuchProcess:
        return f"⚠️ عملية {script_name} غير موجودة."
    except Exception as e:
        logging.error(f"Error stopping bot for user {user_id}: {e}")
        return f"❌ حدث خطأ أثناء إيقاف {script_name}: {e}"


def get_bot_username(script_path):
    try:
        token_value = ""
        username_value = ""
        with open(script_path, 'r', encoding='utf-8', errors='ignore') as file:
            for line in file:
                if "TOKEN" in line and not token_value:
                    token_match = re.search(r'[\'"]([^\'"]*)[\'"]', line)
                    if token_match:
                        token_value = token_match.group(1)
                if "BOT_USERNAME" in line and not username_value:
                    username_match = re.search(r'[\'"]([^\'"]*)[\'"]', line)
                    if username_match:
                        username_value = username_match.group(1)
                if token_value and username_value:
                    break

        if username_value:
            return f"@{username_value}"
        elif token_value:
            return "معرف البوت (تم العثور على توكن)"
        return "تعذر الحصول على معرف البوت"
    except Exception as e:
        logging.error(f"Error getting bot username from script file {script_path}: {e}")
        return "تعذر الحصول على معرف البوت"

@bot.message_handler(content_types=['document'])
def handle_file(message):
    try:
        user_id = message.from_user.id

        if not check_subscription(user_id):
            channels = get_subscription_channels()
            if channels:
                markup = types.InlineKeyboardMarkup()
                for channel_username, channel_id in channels:
                    if channel_username:
                        channel_url = f"https://t.me/{channel_username}"
                    else:
                        try:
                            chat = bot.get_chat(channel_id)
                            if chat.username:
                                channel_url = f"https://t.me/{chat.username}"
                            else:
                                channel_url = f"https://t.me/c/{str(channel_id)[4:]}"
                        except:
                            channel_url = f"https://t.me/c/{str(channel_id)[4:]}"

                    channel_button = types.InlineKeyboardButton(f"الاشتراك في القناة 📢", url=channel_url)
                    markup.add(channel_button)

                check_button = types.InlineKeyboardButton("✅ تحقق من الاشتراك", callback_data='check_subscription', style='danger')
                markup.add(check_button)

                bot.send_message(
                    message.chat.id,
                    "طلب بسيط إشترك في القنوات لاستخدام البوت 👇😄😉 :\n\n"
                    "بعد الاشتراك، اضغط على زر التحقق أو /start ",
                    reply_markup=markup
                )
            else:
                bot.send_message(message.chat.id, "❌ لم يتم تعيين قنوات اشتراك إجبارية. يرجى التواصل مع الأدمن.")
            return

        handle_file_upload(message)
    except Exception as e:
        logging.error(f"Error in file handler for user {message.from_user.id}: {e}")
        bot.reply_to(message, f"❌ حدث خطأ أثناء معالجة الملف: {str(e)}")

def handle_file_upload(message):
    user_id = message.from_user.id

    with lock:
        c.execute("SELECT username FROM banned_users WHERE user_id = ?", (user_id,))
        if c.fetchone() or message.from_user.username in banned_users:
            bot.send_message(message.chat.id, "⁉️ تم حظرك من البوت. تواصل مع المطور @TT_1_TT")
            return

    if message.document.file_size > 20 * 1024 * 1024:
        bot.reply_to(message, "❌ حجم الملف كبير جداً! الحد الأقصى المسموح به هو 20MB")
        return

    current_limit = get_upload_limit(user_id)
    with lock:
        c.execute("SELECT COUNT(*) FROM uploaded_files WHERE user_id = ? AND status = 'active'", (user_id,))
        result = c.fetchone()
        active_files = result[0] if result else 0

    if active_files >= current_limit:
        bot.reply_to(message, f"❌ لقد وصلت إلى حد الرفع الحالي ({current_limit})\n"
                             f"يمكنك زيادة الحد عن طريق دعوة مستخدمين جدد")
        return

    file_id = message.document.file_id
    file_info = bot.get_file(file_id)
    original_file_name = message.document.file_name

    if not original_file_name.endswith('.py'):
        bot.reply_to(message, " ❌ هذا بوت خاص برفع ملفات بايثون فقط.")
        return

    user_uploaded_dir = os.path.join(uploaded_files_dir, str(user_id))
    if not os.path.exists(user_uploaded_dir):
        os.makedirs(user_uploaded_dir)

    script_path = os.path.join(user_uploaded_dir, original_file_name)
    download_message = bot.send_message(message.chat.id, f"⏬ جاري تنزيل الملف: 0%")

    with open(script_path, 'wb') as new_file:
        response = requests.get(f'https://api.telegram.org/file/bot{BOT_TOKEN}/{file_info.file_path}', stream=True)
        total_size = int(response.headers.get('content-length', 0))
        downloaded = 0
        chunk_size = 1024 * 1024

        for data in response.iter_content(chunk_size=chunk_size):
            downloaded += len(data)
            new_file.write(data)
            progress = int(100 * downloaded / total_size)
            if progress % 10 == 0 or downloaded == total_size:
                try:
                    bot.edit_message_text(
                        chat_id=message.chat.id,
                        message_id=download_message.message_id,
                        text=f"⏬ جاري تنزيل الملف: {progress}%"
                    )
                except Exception as e:
                    logging.warning(f"Failed to edit download message for user {user_id}: {e}")
                    pass

    bot.edit_message_text(
        chat_id=message.chat.id,
        message_id=download_message.message_id,
        text=f"✅ تم تنزيل الملف بنجاح: {original_file_name}"
    )

    send_for_approval(user_id, script_path, original_file_name, message)

    with lock:
        c.execute("INSERT INTO uploaded_files (user_id, file_name, upload_date, original_file_name) VALUES (?, ?, ?, ?)",
                 (user_id, script_path, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), original_file_name))
        conn.commit()

def send_for_approval(user_id, file_path, original_file_name, message):
    try:
        admins = get_admins()
        admin_ids_from_db = [admin[0] for admin in admins]
        all_admin_ids = list(set(ADMIN_IDS + admin_ids_from_db))

        for admin_id in all_admin_ids:
            try:
                with open(file_path, 'rb') as file:
                    bot.send_document(
                        admin_id,
                        file,
                        caption=f"📤 ملف جديد من @{message.from_user.username or 'بدون يوزر'} (ID: {user_id})\n"
                                f"📝 اسم الملف: {original_file_name}"
                    )

                try:
                    code_preview = get_code_preview(file_path)
                    if len(code_preview) > 4000:
                        code_preview = code_preview[:4000] + "\n... (تم اقتطاع الجزء الزائد)"

                    bot.send_message(
                        admin_id,
                        f"📄 معاينة الكود (200 سطر):\n```python\n{code_preview}\n```",
                        parse_mode='Markdown'
                    )
                except Exception as e:
                    logging.error(f"Error sending preview to admin {admin_id}: {e}")
                    bot.send_message(admin_id, "❌ تعذر إرسال معاينة الكود")

                markup = types.InlineKeyboardMarkup()
                approve_button = types.InlineKeyboardButton(
                    "✅ موافقة",
                    callback_data=f'approve_{user_id}_{original_file_name}'
                , style='primary')
                reject_button = types.InlineKeyboardButton(
                    "❌ رفض",
                    callback_data=f'reject_{user_id}_{original_file_name}'
                , style='danger')
                markup.add(approve_button, reject_button)

                bot.send_message(
                    admin_id,
                    "اختر الإجراء:",
                    reply_markup=markup
                )
            except Exception as e:
                logging.error(f"Error sending to admin {admin_id}: {e}")

        bot.reply_to(
            message,
            "📤 تم إرسال ملفك إلى الأدمن للمراجعة والموافقة. سيتم إعلامك بالنتيجة قريباً."
        )

    except Exception as e:
        logging.error(f"Error in approval process for user {user_id}: {e}")
        bot.reply_to(message, "❌ حدث خطأ أثناء معالجة الملف")

@bot.callback_query_handler(func=lambda call: call.data.startswith(('approve_', 'reject_')))
def handle_approval(call):
    try:
        data_parts = call.data.split('_')
        action = data_parts[0]
        user_id = int(data_parts[1])
        original_file_name = '_'.join(data_parts[2:])

        user_script_dir = os.path.join(uploaded_files_dir, str(user_id))
        file_path = os.path.join(user_script_dir, original_file_name)


        if action == 'approve':
            install_and_run_uploaded_file(file_path, user_id, original_file_name)
            bot_username = get_bot_username(file_path)

            markup = types.InlineKeyboardMarkup()
            stop_button = types.InlineKeyboardButton(f"🔴 إيقاف", callback_data=f'stop_{user_id}_{original_file_name}')
            delete_button = types.InlineKeyboardButton(f"🗑 حذف", callback_data=f'delete_{user_id}_{original_file_name}')
            view_logs_button = types.InlineKeyboardButton(f"📄 عرض السجلات", callback_data=f'viewlog_{user_id}_{original_file_name}')
            markup.row(stop_button, delete_button)
            markup.row(view_logs_button)

            bot.send_message(
                user_id,
                f"✅ تمت الموافقة على ملفك!\n\n"
                f"تم رفع ملف بوتك بنجاح ✅\n\n"
                f"📄 إسم الملف: {original_file_name}\n"
                f"🤖 معرف البوت: {bot_username}\n"
                f"📊 يمكنك عرض سجلات التشغيل بالضغط لى زر 'عرض السجلات'\n\n"
                f"يمكنك إيقاف أو حذف البوت باستخدام الأزرار أدناه:",
                reply_markup=markup
            )
            bot.answer_callback_query(call.id, "✅ تمت الموافقة على الملف!")

            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=f"✅ تم الموافقة على ملف {original_file_name} للمستخدم {user_id}",
                reply_markup=None
            )

        elif action == 'reject':
            try:
                if os.path.exists(file_path):
                    os.remove(file_path)

                user_script_dir = os.path.dirname(file_path)
                if os.path.exists(user_script_dir) and not os.listdir(user_script_dir):
                    os.rmdir(user_script_dir)

                with lock:
                    c.execute("UPDATE uploaded_files SET status = 'rejected' WHERE user_id = ? AND original_file_name = ?", (user_id, original_file_name))
                    conn.commit()

            except Exception as e:
                logging.error(f"Error deleting rejected file {file_path}: {e}")
                pass

            bot.send_message(user_id, "❌ تم رفض ملفك من قبل الأدمن.")
            bot.answer_callback_query(call.id, "❌ تم رفض الملف!")
            bot.edit_message_text(
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                text=f"❌ تم رفض ملف {original_file_name} للمستخدم {user_id}",
                reply_markup=None
            )

    except Exception as e:
        logging.error(f"Error handling approval callback {call.data}: {e}")
        bot.answer_callback_query(call.id, "❌ حدث خطأ في المعالجة")


@bot.callback_query_handler(func=lambda call: call.data == 'admin_control')
def show_admin_control(call):
    if is_admin(call.from_user.id):
        bot.edit_message_text(
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            text="🛠 لوحة تحكم الأدمن",
            reply_markup=admin_control_panel()
        )
    else:
        bot.answer_callback_query(call.id, "❌ ليس لديك صلاحية الوصول!")

@bot.callback_query_handler(func=lambda call: call.data in [
    'broadcast_text', 'broadcast_media', 'user_stats',
    'ban_user', 'unban_user', 'set_limit', 'reset_limits',
    'add_channel', 'remove_channel', 'list_channels', 'view_scripts',
    'add_admin', 'remove_admin', 'list_admins'
])
def handle_admin_actions(call):
    if not is_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "❌ ليس لديك صلاحية الوصول!")
        return

    if call.data == 'broadcast_text':
        bot.send_message(call.message.chat.id, "أرسل النص الذي تريد إذاعته:")
        bot.register_next_step_handler(call.message, process_broadcast_text)

    elif call.data == 'broadcast_media':
        bot.send_message(call.message.chat.id, "أرسل الصورة/الملف الذي تريد إذاعته:")
        bot.register_next_step_handler(call.message, process_broadcast_media)

    elif call.data == 'user_stats':
        with lock:
            c.execute("SELECT COUNT(*) FROM users")
            total_users = c.fetchone()[0]
            c.execute("SELECT COUNT(*) FROM referrals WHERE used = 1")
            total_referrals = c.fetchone()[0]
            c.execute("SELECT COUNT(*) FROM uploaded_files WHERE status = 'active'")
            active_bots = c.fetchone()[0]


        bot.send_message(
            call.message.chat.id,
            f"📊 إحصائيات المستخدمين:\n"
            f"- إجمالي المستخدمين: {total_users}\n"
            f"- إجمالي الإحالات: {total_referrals}\n"
            f"- عدد البوتات النشطة: {active_bots}"
        )

    elif call.data == 'ban_user':
        bot.send_message(call.message.chat.id, "أرسل معرف المستخدم الذي تريد حظره (مثال: @username أو user_id):")
        bot.register_next_step_handler(call.message, process_ban_user)

    elif call.data == 'unban_user':
        bot.send_message(call.message.chat.id, "أرسل معرف المستخدم الذي تريد فك حظره (مثال: @username أو user_id):")
        bot.register_next_step_handler(call.message, process_unban_user)

    elif call.data == 'set_limit':
        bot.send_message(call.message.chat.id, "أرسل معرف المستخدم والحد الجديد (مثال: @username 5 أو user_id 5):")
        bot.register_next_step_handler(call.message, process_set_limit)

    elif call.data == 'reset_limits':
        with lock:
            c.execute("UPDATE users SET upload_limit = ?", (DEFAULT_UPLOAD_LIMIT,))
            conn.commit()
        bot.send_message(call.message.chat.id, f"✅ تم تصفير حدود جميع المستخدمين إلى {DEFAULT_UPLOAD_LIMIT}")

    elif call.data == 'add_channel':
        bot.send_message(
            call.message.chat.id,
            "أرسل معرف القناة (يوزرنيم أو ID) لإضافتها كقناة اشتراك إجبارية:\n"
            "مثال: @channel_username\n"
            "أو  -1001234567890"
        )
        bot.register_next_step_handler(call.message, process_add_channel)

    elif call.data == 'remove_channel':
        channels = get_subscription_channels()
        if not channels:
            bot.answer_callback_query(call.id, "❌ لا توجد قنوات مضافة")
            return

        markup = types.InlineKeyboardMarkup()
        for channel_username, channel_id in channels:
            if channel_username:
                display_name = f"@{channel_username}"
            else:
                display_name = f"ID: {channel_id}"
            btn = types.InlineKeyboardButton(display_name, callback_data=f'remove_ch_{channel_id}')
            markup.add(btn)

        bot.send_message(call.message.chat.id, "اختر القناة التي تريد إزالتها:", reply_markup=markup)

    elif call.data == 'list_channels':
        channels = get_subscription_channels()
        if not channels:
            bot.answer_callback_query(call.id, "❌ لا توجد قنوات مضافة")
            return

        channels_list = []
        for i, (channel_username, channel_id) in enumerate(channels, 1):
            if channel_username:
                display_name = f"@{channel_username}"
            else:
                display_name = f"ID: {channel_id}"
            channels_list.append(f"{i}. {display_name}")

        bot.send_message(call.message.chat.id, "📡 القنوات الإجبارية الحالية:\n" + "\n".join(channels_list))

    elif call.data == 'view_scripts':
        active_scripts = []
        with lock:
            for user_id, script_info in bot_scripts.items():
                if script_info.get('script_name') and script_info.get('process') and psutil.pid_exists(script_info['process'].pid):
                    active_scripts.append(
                        f"- {script_info['script_name']} بواسطة @{script_info.get('uploader', 'N/A')} (ID: {user_id})"
                    )

        if active_scripts:
            bot.send_message(call.message.chat.id, "📂 البوتات النشطة:\n" + "\n".join(active_scripts))
        else:
            bot.send_message(call.message.chat.id, "⚠️ لا يوجد بوتات نشطة حالياً")

    elif call.data == 'add_admin':
        bot.send_message(call.message.chat.id, "أرسل معرف المستخدم (user_id) لإضافته كأدمن:")
        bot.register_next_step_handler(call.message, process_add_admin)

    elif call.data == 'remove_admin':
        admins = get_admins()
        all_admins_for_removal = list(set(ADMIN_IDS + [admin[0] for admin in admins]))

        if ADMIN_IDS and ADMIN_IDS[0] in all_admins_for_removal:
             all_admins_for_removal.remove(ADMIN_IDS[0])

        if not all_admins_for_removal:
            bot.answer_callback_query(call.id, "❌ لا يوجد أدمن لإزالته (عدا الأدمن الافتراضي).")
            return

        markup = types.InlineKeyboardMarkup()
        for admin_id in all_admins_for_removal:
            try:
                user_info = bot.get_chat(admin_id)
                display_name = f"@{user_info.username}" if user_info.username else f"ID: {admin_id}"
            except Exception:
                display_name = f"ID: {admin_id} (غير معروف)"
            btn = types.InlineKeyboardButton(display_name, callback_data=f'remove_ad_{admin_id}')
            markup.add(btn)

        bot.send_message(call.message.chat.id, "اختر الأدمن الذي تريد إزالته:", reply_markup=markup)


    elif call.data == 'list_admins':
        admins = get_admins()
        hardcoded_admins = list(ADMIN_IDS)
        all_admins = list(set(hardcoded_admins + [admin[0] for admin in admins]))

        if not all_admins:
            bot.answer_callback_query(call.id, "❌ لا يوجد أدمن")
            return

        admins_list = []
        for i, admin_id in enumerate(all_admins, 1):
            try:
                user_info = bot.get_chat(admin_id)
                display_name = f"@{user_info.username}" if user_info.username else f"ID: {admin_id}"
            except Exception:
                display_name = f"ID: {admin_id} (غير معروف)"
            admins_list.append(f"{i}. {display_name}")

        bot.send_message(call.message.chat.id, "👥 قائمة الأدمن الحالية:\n" + "\n".join(admins_list))


def process_broadcast_text(message):
    if not is_admin(message.from_user.id):
        return

    sent = 0
    failed = 0
    current_user_chats = list(user_chats.keys())
    for chat_id in current_user_chats:
        try:
            bot.send_message(chat_id, message.text)
            sent += 1
        except Exception as e:
            logging.error(f"Failed to send broadcast to {chat_id}: {e}")
            failed += 1

    bot.reply_to(message, f"✅ تم إرسال الرسالة إلى {sent} مستخدم\n❌ فشل الإرسال لـ {failed} مستخدم")

def process_broadcast_media(message):
    if not is_admin(message.from_user.id):
        return

    file_id = None
    send_func = None
    caption = message.caption

    if message.content_type == 'photo':
        file_id = message.photo[-1].file_id
        send_func = bot.send_photo
    elif message.content_type == 'document':
        file_id = message.document.file_id
        send_func = bot.send_document
    elif message.content_type == 'video':
        file_id = message.video.file_id
        send_func = bot.send_video
    elif message.content_type == 'audio':
        file_id = message.audio.file_id
        send_func = bot.send_audio
    else:
        bot.reply_to(message, "نوع الوسائط غير مدعوم للإذاعة.")
        return

    sent = 0
    failed = 0
    current_user_chats = list(user_chats.keys())
    for chat_id in current_user_chats:
        try:
            send_func(chat_id, file_id, caption=caption)
            sent += 1
        except Exception as e:
            logging.error(f"Failed to send media broadcast to {chat_id}: {e}")
            failed += 1

    bot.reply_to(message, f"✅ تم إرسال الوسائط إلى {sent} مستخدم\n❌ فشل الإرسال لـ {failed} مستخدم")

def process_ban_user(message):
    if not is_admin(message.from_user.id):
        return

    target_id_or_username = message.text.strip()
    user_id_to_ban = None
    username_to_ban = None

    if target_id_or_username.startswith('@'):
        username_to_ban = target_id_or_username.lstrip('@')
        with lock:
            c.execute("SELECT user_id FROM users WHERE username = ?", (username_to_ban,))
            result = c.fetchone()
            if result:
                user_id_to_ban = result[0]
    else:
        try:
            user_id_to_ban = int(target_id_or_username)
            with lock:
                c.execute("SELECT username FROM users WHERE user_id = ?", (user_id_to_ban,))
                result = c.fetchone()
                if result:
                    username_to_ban = result[0]
        except ValueError:
            bot.reply_to(message, "❌ صيغة غير صحيحة. يرجى إرسال معرف المستخدم (ID) أو اليوزرنيم (@username).")
            return

    if user_id_to_ban:
        if user_id_to_ban in ADMIN_IDS:
            bot.reply_to(message, "⚠️ لا يمكن حظر الأدمن الافتراضي.")
            return

        with lock:
            c.execute("SELECT 1 FROM admins WHERE user_id = ?", (user_id_to_ban,))
            if c.fetchone():
                bot.reply_to(message, "⚠️ لا يمكن حظر الأدمن.")
                return

        with lock:
            c.execute("INSERT OR REPLACE INTO banned_users (user_id, username) VALUES (?, ?)", (user_id_to_ban, username_to_ban))
            conn.commit()
        if username_to_ban:
            banned_users.add(username_to_ban)
        bot.reply_to(message, f"✅ تم حظر المستخدم {target_id_or_username}.")
        try:
            bot.send_message(user_id_to_ban, "⁉️ تم حظرك من البوت. تواصل مع المطور @TT_1_TT")
        except Exception as e:
            logging.warning(f"Could not notify banned user {user_id_to_ban}: {e}")
    else:
        bot.reply_to(message, f"❌ لم يتم العثور على المستخدم {target_id_or_username}.")

def process_unban_user(message):
    if not is_admin(message.from_user.id):
        return

    target_id_or_username = message.text.strip()
    user_id_to_unban = None
    username_to_unban = None

    if target_id_or_username.startswith('@'):
        username_to_unban = target_id_or_username.lstrip('@')
        with lock:
            c.execute("SELECT user_id FROM users WHERE username = ?", (username_to_unban,))
            result = c.fetchone()
            if result:
                user_id_to_unban = result[0]
    else:
        try:
            user_id_to_unban = int(target_id_or_username)
            with lock:
                c.execute("SELECT username FROM users WHERE user_id = ?", (user_id_to_unban,))
                result = c.fetchone()
                if result:
                    username_to_unban = result[0]
        except ValueError:
            bot.reply_to(message, "❌ صيغة غير صحيحة. يرجى إرسال معرف المستخدم (ID) أو اليوزرنيم (@username).")
            return

    if user_id_to_unban:
        with lock:
            c.execute("DELETE FROM banned_users WHERE user_id = ?", (user_id_to_unban,))
            conn.commit()
        if username_to_unban in banned_users:
            banned_users.remove(username_to_unban)
        bot.reply_to(message, f"✅ تم فك حظر المستخدم {target_id_or_username}.")
    else:
        bot.reply_to(message, f"❌ المستخدم {target_id_or_username} غير محظور أو لم يتم العثور عليه.")


def process_set_limit(message):
    if not is_admin(message.from_user.id):
        return

    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "❌ صيغة غير صحيحة. استخدم: @username 5 أو user_id 5")
        return

    target_identifier = parts[0]
    try:
        new_limit = int(parts[1])
    except ValueError:
        bot.reply_to(message, "❌ الرجاء إدخال رقم صحيح للحد الجديد.")
        return

    user_id_target = None
    username_target = None

    if target_identifier.startswith('@'):
        username_target = target_identifier.lstrip('@')
        with lock:
            c.execute("SELECT user_id FROM users WHERE username = ?", (username_target,))
            result = c.fetchone()
            if result:
                user_id_target = result[0]
    else:
        try:
            user_id_target = int(target_identifier)
            with lock:
                c.execute("SELECT username FROM users WHERE user_id = ?", (user_id_target,))
                result = c.fetchone()
                if result:
                    username_target = result[0]
        except ValueError:
            bot.reply_to(message, "❌ معرف المستخدم غير صحيح (يجب أن يكون رقمًا أو يوزرنيم).")
            return

    if user_id_target:
        with lock:
            c.execute("UPDATE users SET upload_limit = ? WHERE user_id = ?", (new_limit, user_id_target))
            conn.commit()

            if c.rowcount > 0:
                bot.reply_to(message, f"✅ تم تحديث حد الرفع لـ {target_identifier} إلى {new_limit}.")
            else:
                bot.reply_to(message, f"❌ لم يتم العثور على المستخدم {target_identifier}.")
    else:
        bot.reply_to(message, f"❌ لم يتم العثور على المستخدم {target_identifier}.")


def process_add_channel(message):
    if not is_admin(message.from_user.id):
        return

    channel_info = message.text.strip()
    channel_id = None
    channel_username = None

    if channel_info.startswith('@'):
        channel_username = channel_info.lstrip('@')
        try:
            chat = bot.get_chat(f"@{channel_username}")
            channel_id = str(chat.id)
        except Exception as e:
            logging.error(f"Error getting channel ID for username: {e}")
            bot.reply_to(message, f"❌ تعذر العثور على القناة أو البوت ليس عضواً فيها: {channel_info}. تأكد أن البوت أدمن في القناة.")
            return
    elif channel_info.startswith('-100') or channel_info.isdigit():
        channel_id = channel_info
        try:
            chat = bot.get_chat(channel_id)
            channel_username = chat.username if chat.username else None
        except Exception as e:
            logging.error(f"Error getting channel info for ID: {e}")
            bot.reply_to(message, f"❌ تعذر العثور على القناة بالمعرف: {channel_info}. تأكد أن البوت عضواً في القناة.")
            return
    else:
        bot.reply

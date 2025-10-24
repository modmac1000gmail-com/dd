from flask import Flask, request, jsonify, render_template, session, redirect, url_for, send_from_directory
import os
import json
import psycopg2
from psycopg2.extras import RealDictCursor
import bcrypt
import secrets
import re
import random
import hashlib
from datetime import datetime, timedelta
from email_service import send_verification_code, generate_verification_code
from wallet_service_new import RogerWalletNew
from functools import wraps
import requests
from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail
import jwt  # JWT للمصادقة

# تحميل متغيرات البيئة من ملف .env إذا كان موجود
def load_env_file():
    env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), '.env')
    if os.path.exists(env_path):
        print(f"📁 تحميل متغيرات البيئة من: {env_path}")
        with open(env_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    os.environ[key.strip()] = value.strip()
                    print(f"✅ تم تحميل: {key.strip()}")

# تحميل متغيرات البيئة
load_env_file()

# إعداد Flask مع مسارات صحيحة للمجلدات
# الحصول على المسار الأساسي للمشروع
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_DIR = os.path.join(BASE_DIR, 'frontend', 'templates')
STATIC_DIR = os.path.join(BASE_DIR, 'frontend', 'static')

app = Flask(__name__, 
            template_folder=TEMPLATE_DIR,
            static_folder=STATIC_DIR)

# إعدادات الـ Session المحسنة
app.secret_key = os.environ.get('SECRET_KEY', 'roger-loyalty-secret-key-2024-very-long-and-secure')
app.config['SESSION_TYPE'] = 'filesystem'
app.config['SESSION_PERMANENT'] = True
app.config['SESSION_USE_SIGNER'] = True
app.config['PERMANENT_SESSION_LIFETIME'] = 86400  # 24 ساعة
app.config['SESSION_COOKIE_SECURE'] = True  # HTTPS only
app.config['SESSION_COOKIE_HTTPONLY'] = True  # منع JavaScript من الوصول
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'  # حماية من CSRF

# إعدادات قاعدة البيانات
DATABASE_URL = os.environ.get('DATABASE_URL', 'postgresql://postgres:AzGSJxVcpuZTqJFtfkJhshUwjFsKDWBJ@postgres.railway.internal:5432/railway')

# إعدادات SendGrid
SENDGRID_API_KEY = os.environ.get('SENDGRID_API_KEY', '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')
SENDGRID_FROM_EMAIL = os.environ.get('SENDGRID_FROM_EMAIL', 'noreply@rogerburger.com')

# إعدادات JWT
JWT_SECRET_KEY = os.environ.get('JWT_SECRET_KEY', app.secret_key)
JWT_ALGORITHM = 'HS256'
JWT_EXPIRATION_HOURS = 24  # صلاحية التوكن 24 ساعة

# دوال JWT المساعدة
def create_jwt_token(user_data):
    """إنشاء JWT token للمستخدم"""
    try:
        payload = {
            'user_id': user_data.get('id'),
            'email': user_data.get('email'),
            'member_id': user_data.get('member_id'),
            'exp': datetime.utcnow() + timedelta(hours=JWT_EXPIRATION_HOURS),
            'iat': datetime.utcnow()
        }
        token = jwt.encode(payload, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)
        return token
    except Exception as e:
        print(f"❌ خطأ في إنشاء التوكن: {str(e)}")
        return None

def verify_jwt_token(token):
    """التحقق من صحة JWT token"""
    try:
        payload = jwt.decode(token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
        return payload
    except jwt.ExpiredSignatureError:
        print("⏰ التوكن منتهي الصلاحية")
        return None
    except jwt.InvalidTokenError as e:
        print(f"❌ توكن غير صحيح: {str(e)}")
        return None

def token_required(f):
    """Decorator للتحقق من JWT token"""
    @wraps(f)
    def decorated(*args, **kwargs):
        token = None
        
        # التحقق من وجود Authorization header
        if 'Authorization' in request.headers:
            auth_header = request.headers['Authorization']
            try:
                # تنسيق: "Bearer <token>"
                token = auth_header.split(' ')[1]
            except IndexError:
                return jsonify({'success': False, 'message': 'تنسيق التوكن غير صحيح'}), 401
        
        # أو التحقق من الكوكيز
        elif 'auth_token' in request.cookies:
            token = request.cookies.get('auth_token')
        
        if not token:
            return jsonify({'success': False, 'message': 'يجب تسجيل الدخول أولاً'}), 401
        
        # التحقق من صحة التوكن
        current_user = verify_jwt_token(token)
        if not current_user:
            return jsonify({'success': False, 'message': 'التوكن غير صحيح أو منتهي الصلاحية'}), 401
        
        # إضافة بيانات المستخدم للدالة
        return f(current_user, *args, **kwargs)
    
    return decorated

def get_db_connection():
    """إنشاء اتصال بقاعدة البيانات"""
    try:
        # جرب Railway أولاً
        if 'DATABASE_URL' in os.environ:
            database_url = os.environ['DATABASE_URL']
            print(f"🚀 الاتصال بـ Railway: {database_url}")
            conn = psycopg2.connect(database_url, cursor_factory=RealDictCursor)
            print("✅ تم الاتصال بقاعدة البيانات بنجاح")
            return conn
        
        # جرب المتغير المحلي
        DATABASE_URL = "postgresql://postgres:AzGSJxVcpuZTqJFtfkJhshUwjFsKDWBJ@postgres.railway.internal:5432/railway"
        print(f"🏠 الاتصال المحلي: {DATABASE_URL}")
        conn = psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
        print("✅ تم الاتصال بقاعدة البيانات بنجاح")
        return conn
    except Exception as e:
        print(f"❌ خطأ في الاتصال بقاعدة البيانات: {str(e)}")
        return None

def init_db():
    """إنشاء الجداول الأساسية إذا لم تكن موجودة"""
    try:
        print("🔧 بدء تهيئة قاعدة البيانات...")
        
        # تشغيل migrations أولاً
        try:
            from db_migrations import run_migrations
            print("🔄 تشغيل تحديثات قاعدة البيانات...")
            run_migrations()
        except Exception as migrate_error:
            print(f"⚠️ تحذير في تشغيل migrations: {str(migrate_error)}")
        
        conn = get_db_connection()
        if not conn:
            print("❌ فشل في الاتصال بقاعدة البيانات")
            return False
            
        cur = conn.cursor()

        # إعداد جدول point_transactions أولاً
        print("📝 إعداد جدول point_transactions...")
        try:
            # فحص وجود جدول point_transactions
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables 
                    WHERE table_name = 'point_transactions'
                )
            """)
            
            table_exists = cur.fetchone()['exists']
            
            if not table_exists:
                print("🔄 إنشاء جدول point_transactions...")
                
                # إنشاء جدول point_transactions
                cur.execute("""
                    CREATE TABLE point_transactions (
                        id SERIAL PRIMARY KEY,
                        user_email VARCHAR(255) NOT NULL,
                        points INTEGER NOT NULL,
                        transaction_type VARCHAR(50) NOT NULL DEFAULT 'earn',
                        reason VARCHAR(255) NOT NULL,
                        reference_id VARCHAR(100),
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        expires_at TIMESTAMP,
                        status VARCHAR(20) DEFAULT 'active'
                    )
                """)
                
                # إنشاء فهارس
                cur.execute("""
                    CREATE INDEX idx_point_transactions_user_email ON point_transactions(user_email);
                    CREATE INDEX idx_point_transactions_created_at ON point_transactions(created_at);
                    CREATE INDEX idx_point_transactions_type ON point_transactions(transaction_type);
                """)
                
                print("✅ تم إنشاء جدول point_transactions بنجاح")
            else:
                print("✅ جدول point_transactions موجود مسبقاً")
                
        except Exception as e:
            print(f"⚠️ خطأ في إعداد جدول point_transactions: {str(e)}")

        # إعداد جدول notifications
        print("📝 إعداد جدول notifications...")
        try:
            # فحص وجود جدول notifications
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables 
                    WHERE table_name = 'notifications'
                )
            """)
            
            notifications_exists = cur.fetchone()['exists']
            
            if not notifications_exists:
                print("🔄 إنشاء جدول notifications...")
                
                # إنشاء جدول الإشعارات
                cur.execute("""
                    CREATE TABLE notifications (
                        id SERIAL PRIMARY KEY,
                        user_id INTEGER NOT NULL,
                        user_email VARCHAR(255) NOT NULL,
                        type VARCHAR(50) NOT NULL,
                        title VARCHAR(255) NOT NULL,
                        message TEXT NOT NULL,
                        category VARCHAR(50) DEFAULT 'general',
                        is_read BOOLEAN DEFAULT FALSE,
                        action_data JSONB,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """)
                
                # إنشاء الفهارس
                cur.execute("""
                    CREATE INDEX idx_notifications_user_id ON notifications(user_id);
                    CREATE INDEX idx_notifications_created_at ON notifications(created_at);
                    CREATE INDEX idx_notifications_is_read ON notifications(is_read);
                    CREATE INDEX idx_notifications_type ON notifications(type);
                """)
                
                # إضافة إشعارات تجريبية
                cur.execute("""
                    INSERT INTO notifications (user_id, user_email, type, title, message, is_read, action_data, created_at)
                    VALUES 
                        (1, 'test@example.com', 'welcome', 'مرحباً بك في نظام ولاء روجر', 'نرحب بك في نظام ولاء روجر الاحترافي. استمتع بخدماتنا المتميزة!', false, '{"welcome": true}', NOW()),
                        (1, 'test@example.com', 'system', 'تحديث النظام', 'تم تحديث النظام بميزات جديدة ومحسنة لتجربة أفضل', false, '{"version": "2.0"}', NOW() - INTERVAL '1 hour'),
                        (1, 'test@example.com', 'transfer_sent', 'تم إرسال التحويل', 'تم إرسال 100 نقطة إلى أحمد محمد', true, '{"amount": 100, "recipient": "أحمد محمد"}', NOW() - INTERVAL '2 hours'),
                        (1, 'test@example.com', 'request_received', 'طلب تحويل جديد', 'سارة أحمد تطلب تحويل 50 نقطة', false, '{"amount": 50, "requester": "سارة أحمد"}', NOW() - INTERVAL '3 hours'),
                        (1, 'test@example.com', 'support', 'رد من الدعم الفني', 'تم حل مشكلتك بنجاح. شكراً لتواصلك معنا', false, '{"ticket_id": "SUPP001"}', NOW() - INTERVAL '1 day')
                """)
                
                print("✅ تم إنشاء جدول notifications مع البيانات التجريبية")
            else:
                print("✅ جدول notifications موجود مسبقاً")
                
                # التحقق من وجود الأعمدة الجديدة وإضافتها إذا لم تكن موجودة
                try:
                    # إضافة عمود priority إذا لم يكن موجوداً
                    cur.execute("""
                        SELECT column_name FROM information_schema.columns 
                        WHERE table_name = 'notifications' AND column_name = 'priority'
                    """)
                    if not cur.fetchone():
                        cur.execute("ALTER TABLE notifications ADD COLUMN priority VARCHAR(10) DEFAULT 'normal'")
                        print("✅ تم إضافة عمود priority")
                    
                    # إضافة عمود category إذا لم يكن موجوداً
                    cur.execute("""
                        SELECT column_name FROM information_schema.columns 
                        WHERE table_name = 'notifications' AND column_name = 'category'
                    """)
                    if not cur.fetchone():
                        cur.execute("ALTER TABLE notifications ADD COLUMN category VARCHAR(30) DEFAULT 'general'")
                        print("✅ تم إضافة عمود category")
                    
                    # إضافة عمود metadata إذا لم يكن موجوداً
                    cur.execute("""
                        SELECT column_name FROM information_schema.columns 
                        WHERE table_name = 'notifications' AND column_name = 'metadata'
                    """)
                    if not cur.fetchone():
                        cur.execute("ALTER TABLE notifications ADD COLUMN metadata JSONB DEFAULT '{}'")
                        print("✅ تم إضافة عمود metadata")
                        
                except Exception as alter_error:
                    print(f"⚠️ تحذير في إضافة الأعمدة الجديدة: {alter_error}")
                
        except Exception as e:
            print(f"⚠️ خطأ في إعداد جدول notifications: {str(e)}")

        # إعداد جدول notification_templates
        print("📝 إعداد جدول notification_templates...")
        try:
            # فحص وجود جدول notification_templates
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables 
                    WHERE table_name = 'notification_templates'
                )
            """)
            
            templates_exists = cur.fetchone()['exists']
            
            if not templates_exists:
                print("🔄 إنشاء جدول notification_templates...")
                
                # إنشاء جدول قوالب الإشعارات
                cur.execute("""
                    CREATE TABLE notification_templates (
                        id SERIAL PRIMARY KEY,
                        type VARCHAR(50) UNIQUE NOT NULL,
                        title_template TEXT NOT NULL,
                        message_template TEXT NOT NULL,
                        category VARCHAR(30) DEFAULT 'general',
                        priority VARCHAR(10) DEFAULT 'normal',
                        icon VARCHAR(50),
                        color VARCHAR(7) DEFAULT '#17a2b8',
                        is_active BOOLEAN DEFAULT TRUE,
                        created_at TIMESTAMP DEFAULT NOW()
                    )
                """)
                
                # إدراج قوالب افتراضية
                cur.execute("""
                    INSERT INTO notification_templates (type, title_template, message_template, category, priority, icon, color) VALUES
                    ('transfer_sent', 'تم إرسال التحويل بنجاح ✅', 'تم إرسال {amount} نقطة إلى {recipient_name}', 'financial', 'normal', 'fas fa-arrow-up', '#28a745'),
                    ('transfer_received', 'تم استلام تحويل جديد 💰', 'تم استلام {amount} نقطة من {sender_name}', 'financial', 'high', 'fas fa-arrow-down', '#ffc107'),
                    ('request_received', 'طلب تحويل جديد 📨', '{requester_name} يطلب تحويل {amount} نقطة', 'transfer', 'high', 'fas fa-hand-paper', '#fd7e14'),
                    ('request_accepted', 'تم قبول طلبك ✅', 'تم قبول طلب التحويل وحصلت على {amount} نقطة', 'transfer', 'high', 'fas fa-check-circle', '#28a745'),
                    ('request_rejected', 'تم رفض طلبك ❌', 'تم رفض طلب التحويل من {target_name}', 'transfer', 'normal', 'fas fa-times-circle', '#dc3545'),
                    ('link_created', 'تم إنشاء رابط تحويل 🔗', 'تم إنشاء رابط تحويل لمبلغ {amount} نقطة', 'transfer', 'low', 'fas fa-link', '#6f42c1'),
                    ('link_used', 'تم استخدام رابطك 🎯', 'تم استخدام رابط التحويل من قبل {user_name}', 'transfer', 'normal', 'fas fa-external-link-alt', '#17a2b8'),
                    ('favorite_added', 'تمت إضافتك للمفضلة ⭐', 'أضافك {user_name} إلى قائمة المفضلة', 'social', 'low', 'fas fa-star', '#ffc107'),
                    ('referral_success', 'مكافأة إحالة ناجحة! 🎉', 'حصلت على 50 نقطة لدعوة صديقك {referred_name}', 'reward', 'high', 'fas fa-gift', '#28a745'),
                    ('welcome_bonus', 'مكافأة الانضمام! 🎁', 'حصلت على 50 نقطة إضافية بفضل دعوة {referrer_name}', 'reward', 'high', 'fas fa-star', '#ff6b35'),
                    ('system_update', 'تحديث النظام 🔄', 'تم تحديث النظام بميزات جديدة', 'system', 'normal', 'fas fa-cog', '#6c757d'),
                    ('security_alert', 'تنبيه أمني ⚠️', 'تم اكتشاف نشاط مشبوه في حسابك', 'security', 'urgent', 'fas fa-shield-alt', '#dc3545'),
                    ('balance_low', 'رصيد منخفض 📉', 'رصيدك أصبح أقل من {threshold} نقطة', 'financial', 'normal', 'fas fa-exclamation-triangle', '#ffc107'),
                    ('welcome', 'مرحباً بك! 🎉', 'نرحب بك في نظام ولاء روجر الاحترافي', 'welcome', 'normal', 'fas fa-hand-wave', '#17a2b8'),
                    ('admin_message', 'رسالة من الإدارة 📢', '{admin_message}', 'admin', 'high', 'fas fa-bullhorn', '#6f42c1')
                """)
                
                print("✅ تم إنشاء جدول notification_templates مع القوالب الافتراضية")
            else:
                print("✅ جدول notification_templates موجود مسبقاً")
                
        except Exception as e:
            print(f"⚠️ خطأ في إعداد جدول notification_templates: {str(e)}")

        # إنشاء فهارس point_transactions إذا لم تكن موجودة
        try:
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_point_transactions_user_email 
                ON point_transactions(user_email)
            """)
            
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_point_transactions_created_at 
                ON point_transactions(created_at)
            """)
            
            print("✅ تم إنشاء فهارس point_transactions")
        except Exception as e:
            print(f"⚠️ تحذير في إعداد فهارس point_transactions: {e}")

        # إعداد جدول point_transfers (التحويلات بين المستخدمين)
        print("📝 إعداد جدول point_transfers...")
        try:
            print("🔄 تنفيذ استعلام إنشاء الجدول...")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS point_transfers (
                    id SERIAL PRIMARY KEY,
                    transaction_id VARCHAR(100) UNIQUE NOT NULL DEFAULT 'TXN-' || EXTRACT(EPOCH FROM NOW())::TEXT || '-' || floor(random() * 1000000)::TEXT,
                    sender_email VARCHAR(255) NOT NULL,
                    sender_member_id VARCHAR(50),
                    recipient_email VARCHAR(255) NOT NULL,
                    recipient_member_id VARCHAR(50),
                    amount INTEGER NOT NULL CHECK (amount > 0),
                    reason TEXT,
                    status VARCHAR(20) DEFAULT 'completed' CHECK (status IN ('completed', 'pending', 'cancelled', 'disputed')),
                    is_disputed BOOLEAN DEFAULT FALSE,
                    dispute_status VARCHAR(50) DEFAULT 'none',
                    dispute_reason TEXT,
                    dispute_request_time TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            print("✅ تم إنشاء جدول point_transfers")
            
            # إنشاء فهارس
            print("🔄 إنشاء فهارس point_transfers...")
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_point_transfers_sender 
                ON point_transfers(sender_email)
            """)
            
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_point_transfers_recipient 
                ON point_transfers(recipient_email)
            """)
            
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_point_transfers_created_at 
                ON point_transfers(created_at DESC)
            """)
            
            print("✅ تم إنشاء جميع فهارس point_transfers")
            
            # التحقق من وجود الجدول
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables 
                    WHERE table_name = 'point_transfers'
                )
            """)
            exists = cur.fetchone()['exists']
            print(f"✅ التحقق: جدول point_transfers {'موجود' if exists else 'غير موجود'}!")
            
        except Exception as e:
            print(f"❌ خطأ حرج في إعداد جدول point_transfers: {e}")
            import traceback
            traceback.print_exc()

        # إعداد جدول transfer_favorites (المفضلة)
        print("📝 إعداد جدول transfer_favorites...")
        try:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS transfer_favorites (
                    id SERIAL PRIMARY KEY,
                    user_email VARCHAR(255) NOT NULL,
                    favorite_email VARCHAR(255) NOT NULL,
                    nickname VARCHAR(100),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_email, favorite_email)
                )
            """)
            
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_transfer_favorites_user 
                ON transfer_favorites(user_email)
            """)
            
            print("✅ تم إنشاء جدول transfer_favorites")
        except Exception as e:
            print(f"⚠️ تحذير في إعداد جدول transfer_favorites: {e}")

        # جدول الإشعارات
        print("📝 إنشاء جدول notifications...")
        try:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS notifications (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER,
                    user_email VARCHAR(255) NOT NULL,
                    title VARCHAR(255) NOT NULL,
                    message TEXT NOT NULL,
                    type VARCHAR(50) DEFAULT 'info',
                    is_read BOOLEAN DEFAULT FALSE,
                    related_transaction_id INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # إضافة عمود user_id إذا لم يكن موجوداً
            cur.execute("""
                DO $$ 
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns 
                                 WHERE table_name='notifications' AND column_name='user_id') THEN
                        ALTER TABLE notifications ADD COLUMN user_id INTEGER;
                    END IF;
                END $$;
            """)
            
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_notifications_user 
                ON notifications(user_email, is_read, created_at DESC)
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_notifications_user_id 
                ON notifications(user_id, is_read, created_at DESC)
            """)
            
            print("✅ تم إنشاء جدول notifications")
        except Exception as e:
            print(f"⚠️ تحذير في إعداد جدول notifications: {e}")

        # جدول المتاجر
        print("📝 إنشاء جدول المتاجر...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS merchants (
            id SERIAL PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT UNIQUE,
            phone TEXT,
            api_key TEXT UNIQUE NOT NULL,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)

        # جدول المستخدمين مع جميع أعمدة المحفظة
        print("📝 إنشاء جدول المستخدمين...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id SERIAL PRIMARY KEY,
            member_id TEXT UNIQUE,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            is_verified BOOLEAN DEFAULT FALSE,
            is_active BOOLEAN DEFAULT TRUE,
            full_name TEXT,
            phone TEXT,
            birth_date DATE,
            points INTEGER DEFAULT 0,
            loyalty_tier VARCHAR(20) DEFAULT 'برونزي',
            referral_code VARCHAR(10) UNIQUE,
            referred_by VARCHAR(255),
            total_spent DECIMAL(10,2) DEFAULT 0.00,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # إضافة الأعمدة المفقودة إذا لم تكن موجودة
        print("📝 إضافة أعمدة المحفظة...")
        try:
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS loyalty_tier VARCHAR(20) DEFAULT 'برونزي'")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS referral_code VARCHAR(10) UNIQUE")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS referred_by VARCHAR(255)")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS total_spent DECIMAL(10,2) DEFAULT 0.00")
            print("✅ تم إضافة أعمدة المحفظة بنجاح")
        except Exception as e:
            print(f"⚠️ تحذير في إضافة الأعمدة: {e}")

        # جدول رموز التحقق
        print("📝 إنشاء جدول رموز التحقق...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS verification_codes (
            id SERIAL PRIMARY KEY,
            email TEXT NOT NULL,
            phone TEXT,
            member_id TEXT,
            code TEXT NOT NULL,
            code_type TEXT NOT NULL CHECK (code_type IN ('register', 'login', 'payment', 'reset', 'password_reset', 'transfer')),
            expires_at TIMESTAMP NOT NULL,
            is_used BOOLEAN DEFAULT FALSE,
            attempts INTEGER DEFAULT 0,
            used_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # إضافة القيد إذا كانت الجدول موجود مسبقاً
        try:
            cur.execute("""
                ALTER TABLE verification_codes 
                DROP CONSTRAINT IF EXISTS verification_codes_code_type_check;
            """)
            cur.execute("""
                ALTER TABLE verification_codes 
                ADD CONSTRAINT verification_codes_code_type_check 
                CHECK (code_type IN ('register', 'login', 'payment', 'reset', 'password_reset', 'transfer'));
            """)
            cur.execute("ALTER TABLE verification_codes ADD COLUMN IF NOT EXISTS attempts INTEGER DEFAULT 0")
            cur.execute("ALTER TABLE verification_codes ADD COLUMN IF NOT EXISTS used_at TIMESTAMP")
        except Exception as e:
            print(f"⚠️ تحذير في تحديث verification_codes: {e}")

        # جدول المعاملات
        print("📝 إنشاء جدول المعاملات...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id SERIAL PRIMARY KEY,
            user_id INTEGER REFERENCES users(id),
            merchant_id INTEGER REFERENCES merchants(id),
            points INTEGER NOT NULL,
            transaction_type TEXT NOT NULL,
            description TEXT,
            verification_code TEXT,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)

        # جدول رموز التحقق للمدفوعات
        print("📝 إنشاء جدول رموز المدفوعات...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS payment_verifications (
            id SERIAL PRIMARY KEY,
            user_id INTEGER REFERENCES users(id),
            merchant_id INTEGER REFERENCES merchants(id),
            amount INTEGER NOT NULL,
            verification_code TEXT NOT NULL,
            expires_at TIMESTAMP NOT NULL,
            is_used BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)

        # جداول نظام المحفظة
        print("📝 إنشاء جداول نظام المحفظة...")
        
        # جدول حركات النقاط
        cur.execute("""
        CREATE TABLE IF NOT EXISTS point_transactions (
            id SERIAL PRIMARY KEY,
            user_email VARCHAR(255) NOT NULL,
            points INTEGER NOT NULL,
            transaction_type VARCHAR(50) NOT NULL,
            reason VARCHAR(255) NOT NULL,
            reference_id VARCHAR(100),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP,
            status VARCHAR(20) DEFAULT 'active'
        );
        """)
        
        # جدول التحويلات بين المستخدمين
        print("📝 إنشاء جدول التحويلات...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS point_transfers (
            id SERIAL PRIMARY KEY,
            transaction_id VARCHAR(100) UNIQUE NOT NULL,
            sender_email VARCHAR(255) NOT NULL,
            sender_member_id VARCHAR(50) NOT NULL,
            recipient_email VARCHAR(255) NOT NULL,
            recipient_member_id VARCHAR(50) NOT NULL,
            amount INTEGER NOT NULL,
            reason TEXT,
            status VARCHAR(20) DEFAULT 'completed',
            is_disputed BOOLEAN DEFAULT FALSE,
            dispute_status VARCHAR(50) DEFAULT 'none',
            dispute_reason TEXT,
            dispute_request_time TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT positive_amount CHECK (amount > 0)
        );
        """)
        
        # إنشاء فهارس للتحويلات
        cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_transfers_sender ON point_transfers(sender_email);
        CREATE INDEX IF NOT EXISTS idx_transfers_recipient ON point_transfers(recipient_email);
        CREATE INDEX IF NOT EXISTS idx_transfers_status ON point_transfers(status);
        CREATE INDEX IF NOT EXISTS idx_transfers_created ON point_transfers(created_at);
        """)
        
        # جدول مستويات الولاء
        cur.execute("""
        CREATE TABLE IF NOT EXISTS loyalty_tiers (
            id SERIAL PRIMARY KEY,
            tier_name VARCHAR(50) NOT NULL,
            min_points INTEGER NOT NULL,
            points_multiplier DECIMAL(3,2) DEFAULT 1.00,
            benefits TEXT,
            color VARCHAR(7) DEFAULT '#666666'
        );
        """)
        
        # إدراج مستويات الولاء الجديدة (الشروط بالنقاط)
        cur.execute("""
        INSERT INTO loyalty_tiers (tier_name, min_points, points_multiplier, benefits, color) 
        VALUES 
            ('برونزي', 0, 1.00, 'إشعارات بالعروض + خصم 2٪', '#cd7f32'),
            ('فضي', 5000, 1.50, 'خصم 4٪ + مشروب مجاني بعد 10 طلبات', '#c0c0c0'),
            ('ذهبي', 20000, 2.00, 'خصم 7٪ + وجبة مجانية شهريًا', '#ffd700'),
            ('بلاتيني', 80000, 2.50, 'خصم 10٪ + هدية فصلية + أولوية دعم', '#e5e4e2'),
            ('ماسي', 200000, 3.00, 'خصم 15٪ + وجبتان مجانيتان شهريًا + هدية مميزة', '#b9f2ff'),
            ('نخبة', 450000, 3.50, 'خصم 20٪ دائم + دعوات VIP + هدية فاخرة سنوية', '#9333ea')
        ON CONFLICT (tier_name) DO UPDATE SET 
            min_points = EXCLUDED.min_points,
            points_multiplier = EXCLUDED.points_multiplier,
            benefits = EXCLUDED.benefits,
            color = EXCLUDED.color;
        """)
        
        # دالة حساب المستوى بناءً على النقاط
        def calculate_loyalty_tier(points):
            """حساب مستوى الولاء بناءً على النقاط"""
            if points >= 450000:
                return 'نخبة'
            elif points >= 200000:
                return 'ماسي'
            elif points >= 80000:
                return 'بلاتيني'
            elif points >= 20000:
                return 'ذهبي'
            elif points >= 5000:
                return 'فضي'
            else:
                return 'برونزي'
        
        # جدول المكافآت
        cur.execute("""
        CREATE TABLE IF NOT EXISTS rewards (
            id SERIAL PRIMARY KEY,
            title VARCHAR(255) NOT NULL,
            description TEXT,
            points_required INTEGER NOT NULL,
            reward_type VARCHAR(50) NOT NULL,
            value DECIMAL(10,2),
            image_url VARCHAR(500),
            is_active BOOLEAN DEFAULT true,
            expiry_date TIMESTAMP,
            usage_limit INTEGER DEFAULT -1,
            used_count INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # إدراج مكافآت افتراضية
        cur.execute("""
        INSERT INTO rewards (title, description, points_required, reward_type, value) 
        VALUES 
            ('خصم 10 ريال', 'خصم فوري 10 ريال على طلبك القادم', 100, 'discount', 10.00),
            ('خصم 25 ريال', 'خصم فوري 25 ريال على طلبك القادم', 250, 'discount', 25.00),
            ('خصم 50 ريال', 'خصم فوري 50 ريال على طلبك القادم', 500, 'discount', 50.00),
            ('وجبة مجانية', 'احصل على برجر روجر الكلاسيكي مجاناً', 300, 'gift', 35.00),
            ('قسيمة 100 ريال', 'قسيمة شراء بقيمة 100 ريال', 1000, 'voucher', 100.00)
        ON CONFLICT DO NOTHING;
        """)
        
        # جدول الحملات
        cur.execute("""
        CREATE TABLE IF NOT EXISTS campaigns (
            id SERIAL PRIMARY KEY,
            title VARCHAR(255) NOT NULL,
            description TEXT,
            points_multiplier DECIMAL(3,2) DEFAULT 1.00,
            min_purchase DECIMAL(10,2) DEFAULT 0.00,
            start_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            end_date TIMESTAMP,
            is_active BOOLEAN DEFAULT true,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # جدول الإحالات
        cur.execute("""
        CREATE TABLE IF NOT EXISTS referrals (
            id SERIAL PRIMARY KEY,
            referrer_email VARCHAR(255) NOT NULL,
            referred_email VARCHAR(255) NOT NULL,
            referral_code VARCHAR(10) NOT NULL,
            points_awarded INTEGER DEFAULT 0,
            status VARCHAR(20) DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP
        );
        """)
        
        # جدول استخدام المكافآت
        cur.execute("""
        CREATE TABLE IF NOT EXISTS reward_redemptions (
            id SERIAL PRIMARY KEY,
            user_email VARCHAR(255) NOT NULL,
            reward_id INTEGER REFERENCES rewards(id),
            points_used INTEGER NOT NULL,
            redemption_code VARCHAR(20),
            status VARCHAR(20) DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP,
            used_at TIMESTAMP
        );
        """)
        
        # جدول QR Codes الديناميكي - جديد
        print("📱 إنشاء جدول QR Codes الديناميكي...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS qr_codes (
            id SERIAL PRIMARY KEY,
            member_id VARCHAR(50) NOT NULL,
            barcode VARCHAR(20) NOT NULL UNIQUE,
            qr_data TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP NOT NULL,
            is_active BOOLEAN DEFAULT TRUE,
            used_at TIMESTAMP NULL,
            created_by VARCHAR(100) DEFAULT 'system'
        );
        """)
        
        # إنشاء فهارس QR Codes
        print("🔍 إنشاء فهارس QR Codes...")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_qr_codes_member_id ON qr_codes(member_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_qr_codes_barcode ON qr_codes(barcode)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_qr_codes_expires_at ON qr_codes(expires_at)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_qr_codes_active ON qr_codes(is_active)")
        
        # إنشاء دالة تنظيف QR Codes المنتهية الصلاحية
        print("🧹 إنشاء دالة التنظيف التلقائي...")
        cur.execute("""
            CREATE OR REPLACE FUNCTION cleanup_expired_qr_codes()
            RETURNS void AS $$
            BEGIN
                -- حذف الأكواد المنتهية الصلاحية منذ أكثر من ساعة
                DELETE FROM qr_codes 
                WHERE expires_at < NOW() - INTERVAL '1 hour';
                
                -- تعطيل الأكواد المنتهية الصلاحية
                UPDATE qr_codes 
                SET is_active = FALSE 
                WHERE expires_at < NOW() AND is_active = TRUE;
            END;
            $$ LANGUAGE plpgsql;
        """)
        
        # إضافة تعليقات للجدول
        cur.execute("COMMENT ON TABLE qr_codes IS 'جدول أكواد QR الديناميكية للمحفظة'")
        cur.execute("COMMENT ON COLUMN qr_codes.member_id IS 'رقم العضوية المرتبط بالكود'")
        cur.execute("COMMENT ON COLUMN qr_codes.barcode IS 'رقم الباركود الفريد'")
        cur.execute("COMMENT ON COLUMN qr_codes.qr_data IS 'بيانات QR Code المشفرة'")
        cur.execute("COMMENT ON COLUMN qr_codes.expires_at IS 'تاريخ انتهاء صلاحية الكود'")
        
        print("✅ نظام QR Code الديناميكي جاهز!")
        
        # ==================== Transfer System Tables ====================
        # ملاحظة: جدول point_transfers تم إنشاؤه بالفعل في init_db() في بداية الملف
        print("\n💸 نظام التحويلات جاهز (الجدول موجود مسبقاً)")
        
        # إضافة عمود transfer_pin
        print("🔐 إضافة عمود transfer_pin...")
        try:
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS transfer_pin VARCHAR(255)")
            print("✅ تم إضافة عمود transfer_pin")
        except Exception as e:
            print(f"⚠️ عمود transfer_pin موجود مسبقاً")
        
        # جدول رموز التحقق للتحويلات
        print("📝 إنشاء جدول transfer_verifications...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS transfer_verifications (
            id SERIAL PRIMARY KEY,
            member_id VARCHAR(50) NOT NULL,
            email VARCHAR(255) NOT NULL,
            code VARCHAR(10) NOT NULL,
            amount INTEGER NOT NULL,
            recipient_name VARCHAR(255),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP NOT NULL,
            used BOOLEAN DEFAULT FALSE
        );
        """)
        
        cur.execute("CREATE INDEX IF NOT EXISTS idx_verification_code ON transfer_verifications(code)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_verification_member ON transfer_verifications(member_id)")
        
        # جدول المفضلة
        print("📝 إنشاء جدول transfer_favorites...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS transfer_favorites (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL,
            favorite_member_id VARCHAR(50) NOT NULL,
            nickname VARCHAR(255),
            added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, favorite_member_id)
        );
        """)
        
        # جدول سجل النشاط
        print("📝 إنشاء جدول transfer_activity_log...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS transfer_activity_log (
            id SERIAL PRIMARY KEY,
            transfer_id INTEGER,
            action VARCHAR(50) NOT NULL,
            performed_by VARCHAR(100),
            details TEXT,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # جدول حدود التحويل
        print("📝 إنشاء جدول transfer_limits...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS transfer_limits (
            id SERIAL PRIMARY KEY,
            member_id VARCHAR(50) UNIQUE NOT NULL,
            daily_limit INTEGER DEFAULT 10000,
            monthly_limit INTEGER DEFAULT 50000,
            max_per_transaction INTEGER DEFAULT 5000,
            min_per_transaction INTEGER DEFAULT 10,
            requires_verification_above INTEGER DEFAULT 1000,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # جدول القائمة السوداء
        print("📝 إنشاء جدول transfer_blacklist...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS transfer_blacklist (
            id SERIAL PRIMARY KEY,
            member_id VARCHAR(50) NOT NULL,
            blocked_member_id VARCHAR(50) NOT NULL,
            reason TEXT,
            blocked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(member_id, blocked_member_id)
        );
        """)
        
        # جدول نقاط الثقة
        print("📝 إنشاء جدول user_trust_score...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS user_trust_score (
            id SERIAL PRIMARY KEY,
            member_id VARCHAR(50) UNIQUE NOT NULL,
            score INTEGER DEFAULT 100,
            successful_transfers INTEGER DEFAULT 0,
            disputed_transfers INTEGER DEFAULT 0,
            completed_transfers INTEGER DEFAULT 0,
            last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # جدول الفواتير - جديد
        print("📝 إنشاء جدول transfer_invoices...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS transfer_invoices (
            id SERIAL PRIMARY KEY,
            invoice_number VARCHAR(50) UNIQUE NOT NULL,
            transfer_id INTEGER REFERENCES point_transfers(id) ON DELETE CASCADE,
            sender_email VARCHAR(255) NOT NULL,
            recipient_email VARCHAR(255) NOT NULL,
            sender_name VARCHAR(255),
            recipient_name VARCHAR(255),
            amount INTEGER NOT NULL,
            reason TEXT,
            status VARCHAR(20) DEFAULT 'completed',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            invoice_data JSONB,
            is_downloaded BOOLEAN DEFAULT FALSE,
            download_count INTEGER DEFAULT 0,
            last_downloaded_at TIMESTAMP
        );
        """)
        
        cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_invoices_number ON transfer_invoices(invoice_number)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_invoices_sender ON transfer_invoices(sender_email)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_invoices_recipient ON transfer_invoices(recipient_email)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_invoices_date ON transfer_invoices(created_at DESC)")
        
        # جدول العروض والخصومات - للمستقبل
        print("📝 إنشاء جدول offers...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS offers (
            id SERIAL PRIMARY KEY,
            title VARCHAR(255) NOT NULL,
            description TEXT,
            discount_percentage INTEGER,
            discount_amount INTEGER,
            required_points INTEGER,
            max_uses INTEGER,
            current_uses INTEGER DEFAULT 0,
            start_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            end_date TIMESTAMP,
            is_active BOOLEAN DEFAULT TRUE,
            offer_type VARCHAR(50),
            terms_conditions TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # جدول استخدام العروض
        print("📝 إنشاء جدول offer_usage...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS offer_usage (
            id SERIAL PRIMARY KEY,
            offer_id INTEGER REFERENCES offers(id) ON DELETE CASCADE,
            user_email VARCHAR(255) NOT NULL,
            member_id VARCHAR(50),
            used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            points_used INTEGER,
            discount_received INTEGER
        );
        """)
        
        # جدول الكوبونات
        print("📝 إنشاء جدول coupons...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS coupons (
            id SERIAL PRIMARY KEY,
            code VARCHAR(50) UNIQUE NOT NULL,
            description TEXT,
            discount_type VARCHAR(20),
            discount_value INTEGER,
            min_points_required INTEGER DEFAULT 0,
            max_uses INTEGER,
            current_uses INTEGER DEFAULT 0,
            valid_from TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            valid_until TIMESTAMP,
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # جدول استخدام الكوبونات
        print("📝 إنشاء جدول coupon_usage...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS coupon_usage (
            id SERIAL PRIMARY KEY,
            coupon_id INTEGER REFERENCES coupons(id) ON DELETE CASCADE,
            user_email VARCHAR(255) NOT NULL,
            member_id VARCHAR(50),
            used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            discount_applied INTEGER
        );
        """)
        
        # جدول الإحالات (Referrals)
        print("📝 إنشاء جدول referrals...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS referrals (
            id SERIAL PRIMARY KEY,
            referrer_email VARCHAR(255) NOT NULL,
            referrer_member_id VARCHAR(50),
            referred_email VARCHAR(255) NOT NULL,
            referred_member_id VARCHAR(50),
            referral_code VARCHAR(20),
            status VARCHAR(20) DEFAULT 'pending',
            reward_points INTEGER DEFAULT 0,
            reward_given BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP
        );
        """)
        
        # جدول المكافآت اليومية
        print("📝 إنشاء جدول daily_rewards...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS daily_rewards (
            id SERIAL PRIMARY KEY,
            user_email VARCHAR(255) NOT NULL,
            member_id VARCHAR(50),
            reward_date DATE NOT NULL,
            points_earned INTEGER DEFAULT 0,
            streak_days INTEGER DEFAULT 1,
            bonus_multiplier DECIMAL(3,2) DEFAULT 1.0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_email, reward_date)
        );
        """)
        
        # جدول الإنجازات (Achievements)
        print("📝 إنشاء جدول achievements...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS achievements (
            id SERIAL PRIMARY KEY,
            name VARCHAR(255) NOT NULL,
            description TEXT,
            icon VARCHAR(100),
            points_reward INTEGER DEFAULT 0,
            requirement_type VARCHAR(50),
            requirement_value INTEGER,
            badge_color VARCHAR(20),
            is_active BOOLEAN DEFAULT TRUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # جدول إنجازات المستخدمين
        print("📝 إنشاء جدول user_achievements...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS user_achievements (
            id SERIAL PRIMARY KEY,
            user_email VARCHAR(255) NOT NULL,
            member_id VARCHAR(50),
            achievement_id INTEGER REFERENCES achievements(id) ON DELETE CASCADE,
            earned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            is_claimed BOOLEAN DEFAULT FALSE,
            claimed_at TIMESTAMP,
            UNIQUE(user_email, achievement_id)
        );
        """)
        
        # جدول التقييمات والمراجعات
        print("📝 إنشاء جدول reviews...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS reviews (
            id SERIAL PRIMARY KEY,
            user_email VARCHAR(255) NOT NULL,
            member_id VARCHAR(50),
            rating INTEGER CHECK (rating >= 1 AND rating <= 5),
            comment TEXT,
            review_type VARCHAR(50),
            related_id INTEGER,
            is_approved BOOLEAN DEFAULT FALSE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # جدول الرسائل والدعم
        print("📝 إنشاء/تحديث جدول support_tickets...")
        
        # ⚠️ لا نحذف الجدول! فقط ننشئه إذا لم يكن موجوداً
        # هذا يحافظ على جميع التذاكر الموجودة
        print("  📋 التحقق من جدول support_tickets...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS support_tickets (
            id SERIAL PRIMARY KEY,
            ticket_number VARCHAR(20) UNIQUE NOT NULL,
            user_id INTEGER,
            user_email VARCHAR(255),
            full_name VARCHAR(255) NOT NULL,
            phone VARCHAR(20) NOT NULL,
            email VARCHAR(255) NOT NULL,
            subject VARCHAR(500) NOT NULL,
            description TEXT NOT NULL,
            attachment_url TEXT,
            status VARCHAR(50) DEFAULT 'pending',
            priority VARCHAR(20) DEFAULT 'normal',
            admin_response TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            resolved_at TIMESTAMP
        )
        """)
        
        table_exists = True

        
        # إنشاء indexes للدعم
        cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_support_tickets_user_id ON support_tickets(user_id);
        CREATE INDEX IF NOT EXISTS idx_support_tickets_user_email ON support_tickets(user_email);
        CREATE INDEX IF NOT EXISTS idx_support_tickets_email ON support_tickets(email);
        CREATE INDEX IF NOT EXISTS idx_support_tickets_status ON support_tickets(status);
        CREATE INDEX IF NOT EXISTS idx_support_tickets_created_at ON support_tickets(created_at DESC);
        """)
        
        # جدول ردود الدعم
        print("  � إنشاء جدول support_replies الجديد...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS support_replies (
            id SERIAL PRIMARY KEY,
            ticket_id INTEGER REFERENCES support_tickets(id) ON DELETE CASCADE,
            sender_type VARCHAR(20) NOT NULL,
            sender_name VARCHAR(255) NOT NULL,
            message TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """)
        print("  ✅ جدول support_replies جاهز")
        
        # إنشاء index للردود
        cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_support_replies_ticket_id ON support_replies(ticket_id);
        """)
        
        # جدول سجل تغيير النقاط (Audit Log)
        print("📝 إنشاء جدول points_audit_log...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS points_audit_log (
            id SERIAL PRIMARY KEY,
            user_email VARCHAR(255) NOT NULL,
            member_id VARCHAR(50),
            action VARCHAR(50) NOT NULL,
            points_before INTEGER,
            points_after INTEGER,
            points_change INTEGER,
            reason TEXT,
            performed_by VARCHAR(100),
            ip_address VARCHAR(45),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        # جدول الإشعارات المجدولة
        print("📝 إنشاء جدول scheduled_notifications...")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS scheduled_notifications (
            id SERIAL PRIMARY KEY,
            user_email VARCHAR(255) NOT NULL,
            member_id VARCHAR(50),
            title VARCHAR(255) NOT NULL,
            message TEXT NOT NULL,
            notification_type VARCHAR(50),
            scheduled_for TIMESTAMP NOT NULL,
            is_sent BOOLEAN DEFAULT FALSE,
            sent_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        
        print("✅ نظام التحويلات والميزات المستقبلية جاهز!")
        
        # ==========================================
        # 🚀 المميزات المتقدمة للتحويلات
        # ==========================================
        print("\n🎯 بدء تنفيذ المميزات المتقدمة للتحويلات...")
        
        try:
            # حذف الجداول القديمة أولاً لإعادة إنشائها بشكل صحيح
            print("📝 حذف الجداول القديمة للميزات المتقدمة...")
            cur.execute("DROP TABLE IF EXISTS transfer_link_usage CASCADE")
            cur.execute("DROP TABLE IF EXISTS transfer_links CASCADE")
            cur.execute("DROP TABLE IF EXISTS transfer_ratings CASCADE")
            cur.execute("DROP TABLE IF EXISTS transfer_blocklist CASCADE")
            cur.execute("DROP TABLE IF EXISTS user_transfer_limits CASCADE")
            cur.execute("DROP TABLE IF EXISTS transfer_requests CASCADE")
            
            # 1️⃣ جدول طلبات التحويل - بدون FOREIGN KEY constraints
            print("📝 إنشاء جدول transfer_requests...")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS transfer_requests (
                    id SERIAL PRIMARY KEY,
                    requester_id VARCHAR(50) NOT NULL,
                    target_member_id VARCHAR(50) NOT NULL,
                    amount INTEGER NOT NULL,
                    message TEXT,
                    status VARCHAR(20) DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMP NOT NULL,
                    responded_at TIMESTAMP,
                    response_note TEXT,
                    transaction_id VARCHAR(100),
                    rejection_reason TEXT,
                    CHECK (amount > 0),
                    CHECK (status IN ('pending', 'accepted', 'rejected', 'expired'))
                )
            """)
            
            # إضافة الأعمدة إذا لم تكن موجودة
            cur.execute("""
                DO $$ 
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns 
                                 WHERE table_name='transfer_requests' AND column_name='transaction_id') THEN
                        ALTER TABLE transfer_requests ADD COLUMN transaction_id VARCHAR(100);
                    END IF;
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns 
                                 WHERE table_name='transfer_requests' AND column_name='rejection_reason') THEN
                        ALTER TABLE transfer_requests ADD COLUMN rejection_reason TEXT;
                    END IF;
                END $$;
            """)
            
            # إنشاء فهارس للأداء السريع
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_requests_requester ON transfer_requests(requester_id, created_at DESC)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_requests_target ON transfer_requests(target_member_id, created_at DESC)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_requests_status ON transfer_requests(status) WHERE status = 'pending'")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_requests_composite ON transfer_requests(requester_id, target_member_id, status)")
            
            # 2️⃣ جدول حدود التحويل
            print("📝 إنشاء جدول user_transfer_limits...")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS user_transfer_limits (
                    id SERIAL PRIMARY KEY,
                    member_id VARCHAR(50) UNIQUE NOT NULL,
                    daily_limit INTEGER DEFAULT 10000,
                    weekly_limit INTEGER DEFAULT 50000,
                    monthly_limit INTEGER DEFAULT 200000,
                    daily_used INTEGER DEFAULT 0,
                    weekly_used INTEGER DEFAULT 0,
                    monthly_used INTEGER DEFAULT 0,
                    last_daily_reset TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_weekly_reset TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_monthly_reset TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_user_transfer_limits_member ON user_transfer_limits(member_id)")
            
            # 3️⃣ جدول القائمة السوداء
            print("📝 إنشاء جدول transfer_blocklist...")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS transfer_blocklist (
                    id SERIAL PRIMARY KEY,
                    blocker_member_id VARCHAR(50) NOT NULL,
                    blocked_member_id VARCHAR(50) NOT NULL,
                    reason TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(blocker_member_id, blocked_member_id)
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_blocklist_blocker ON transfer_blocklist(blocker_member_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_blocklist_blocked ON transfer_blocklist(blocked_member_id)")
            
            # 4️⃣ جدول التقييمات
            print("📝 إنشاء جدول transfer_ratings...")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS transfer_ratings (
                    id SERIAL PRIMARY KEY,
                    transfer_id INTEGER NOT NULL,
                    transaction_id VARCHAR(100),
                    rater_member_id VARCHAR(50) NOT NULL,
                    rated_member_id VARCHAR(50) NOT NULL,
                    rating INTEGER NOT NULL,
                    comment TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    CHECK (rating >= 1 AND rating <= 5),
                    UNIQUE(transfer_id, rater_member_id)
                )
            """)
            
            # إضافة عمود transaction_id إذا لم يكن موجوداً
            cur.execute("""
                DO $$ 
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns 
                                 WHERE table_name='transfer_ratings' AND column_name='transaction_id') THEN
                        ALTER TABLE transfer_ratings ADD COLUMN transaction_id VARCHAR(100);
                    END IF;
                END $$;
            """)
            
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_ratings_transfer ON transfer_ratings(transfer_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_ratings_transaction ON transfer_ratings(transaction_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_ratings_rated ON transfer_ratings(rated_member_id)")
            
            # 5️⃣ جدول روابط التحويل
            print("📝 إنشاء جدول transfer_links...")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS transfer_links (
                    id SERIAL PRIMARY KEY,
                    creator_member_id VARCHAR(50) NOT NULL,
                    link_code VARCHAR(20) UNIQUE NOT NULL,
                    amount INTEGER NOT NULL,
                    max_uses INTEGER DEFAULT 1,
                    current_uses INTEGER DEFAULT 0,
                    expires_at TIMESTAMP NOT NULL,
                    description TEXT,
                    is_active BOOLEAN DEFAULT TRUE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    CHECK (amount > 0),
                    CHECK (max_uses > 0)
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_links_creator ON transfer_links(creator_member_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_links_code ON transfer_links(link_code)")
            
            # 6️⃣ جدول استخدام روابط التحويل
            print("📝 إنشاء جدول transfer_link_usage...")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS transfer_link_usage (
                    id SERIAL PRIMARY KEY,
                    link_id INTEGER NOT NULL,
                    user_member_id VARCHAR(50) NOT NULL,
                    transfer_id INTEGER NOT NULL,
                    used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(link_id, user_member_id)
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_link_usage_link ON transfer_link_usage(link_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transfer_link_usage_user ON transfer_link_usage(user_member_id)")
            
            # 7️⃣ تحديث جدول point_transfers - إضافة الأعمدة الناقصة
            print("📝 تحديث جدول point_transfers...")
            
            # إضافة transaction_id إذا لم يكن موجوداً
            try:
                cur.execute("""
                    DO $$ 
                    BEGIN
                        IF NOT EXISTS (
                            SELECT 1 FROM information_schema.columns 
                            WHERE table_name = 'point_transfers' AND column_name = 'transaction_id'
                        ) THEN
                            ALTER TABLE point_transfers ADD COLUMN transaction_id VARCHAR(100);
                            UPDATE point_transfers 
                            SET transaction_id = 'TXN-' || EXTRACT(EPOCH FROM created_at)::TEXT || '-' || id::TEXT
                            WHERE transaction_id IS NULL;
                            ALTER TABLE point_transfers ALTER COLUMN transaction_id SET NOT NULL;
                            ALTER TABLE point_transfers ADD CONSTRAINT point_transfers_transaction_id_key UNIQUE (transaction_id);
                            RAISE NOTICE 'تم إضافة transaction_id';
                        ELSE
                            RAISE NOTICE 'transaction_id موجود مسبقاً';
                        END IF;
                    END $$;
                """)
                conn.commit()
                print("✅ تم تحديث transaction_id بنجاح")
            except Exception as tx_error:
                print(f"❌ خطأ في إضافة transaction_id: {tx_error}")
                conn.rollback()
            
            try:
                cur.execute("ALTER TABLE point_transfers ADD COLUMN IF NOT EXISTS sender_id VARCHAR(50)")
                cur.execute("ALTER TABLE point_transfers ADD COLUMN IF NOT EXISTS recipient_id VARCHAR(50)")
                cur.execute("ALTER TABLE point_transfers ADD COLUMN IF NOT EXISTS sender_member_id VARCHAR(50)")
                cur.execute("ALTER TABLE point_transfers ADD COLUMN IF NOT EXISTS recipient_member_id VARCHAR(50)")
                cur.execute("ALTER TABLE point_transfers ADD COLUMN IF NOT EXISTS status VARCHAR(20) DEFAULT 'completed'")
                cur.execute("ALTER TABLE point_transfers ADD COLUMN IF NOT EXISTS can_reverse BOOLEAN DEFAULT FALSE")
                cur.execute("ALTER TABLE point_transfers ADD COLUMN IF NOT EXISTS is_reversed BOOLEAN DEFAULT FALSE")
                cur.execute("ALTER TABLE point_transfers ADD COLUMN IF NOT EXISTS reversed_at TIMESTAMP")
                cur.execute("ALTER TABLE point_transfers ADD COLUMN IF NOT EXISTS reverse_reason TEXT")
                cur.execute("ALTER TABLE point_transfers ADD COLUMN IF NOT EXISTS link_code VARCHAR(20)")
                print("✅ تم إضافة الأعمدة الإضافية")
                
                # نسخ البيانات من الأعمدة القديمة للجديدة
                cur.execute("""
                    UPDATE point_transfers 
                    SET sender_id = (SELECT member_id FROM users WHERE email = sender_email),
                        sender_member_id = (SELECT member_id FROM users WHERE email = sender_email)
                    WHERE (sender_id IS NULL OR sender_member_id IS NULL) AND sender_email IS NOT NULL
                """)
                cur.execute("""
                    UPDATE point_transfers 
                    SET recipient_id = (SELECT member_id FROM users WHERE email = recipient_email),
                        recipient_member_id = (SELECT member_id FROM users WHERE email = recipient_email)
                    WHERE (recipient_id IS NULL OR recipient_member_id IS NULL) AND recipient_email IS NOT NULL
                """)
                conn.commit()
                print("✅ تم تحديث بيانات point_transfers بنجاح")
            except Exception as cols_error:
                print(f"❌ خطأ في إضافة الأعمدة الإضافية: {cols_error}")
                conn.rollback()
            
            # 8️⃣ تحديث جدول transfer_favorites
            print("📝 تحديث جدول transfer_favorites...")
            cur.execute("ALTER TABLE transfer_favorites ADD COLUMN IF NOT EXISTS owner_member_id VARCHAR(50)")
            cur.execute("ALTER TABLE transfer_favorites ADD COLUMN IF NOT EXISTS favorite_member_id VARCHAR(50)")
            cur.execute("ALTER TABLE transfer_favorites ADD COLUMN IF NOT EXISTS transfer_count INTEGER DEFAULT 0")
            cur.execute("ALTER TABLE transfer_favorites ADD COLUMN IF NOT EXISTS total_amount INTEGER DEFAULT 0")
            cur.execute("ALTER TABLE transfer_favorites ADD COLUMN IF NOT EXISTS last_amount INTEGER DEFAULT 0")
            cur.execute("ALTER TABLE transfer_favorites ADD COLUMN IF NOT EXISTS last_transfer_at TIMESTAMP")
            
            print("✅ تم إنشاء جميع المميزات المتقدمة بنجاح!")
            
        except Exception as advanced_error:
            print(f"⚠️ تحذير في المميزات المتقدمة: {advanced_error}")
        
        print("💾 جاري حفظ التغييرات في قاعدة البيانات...")
        conn.commit()
        print("✅ تم حفظ جميع التغييرات بنجاح!")
        
        cur.close()
        conn.close()
        
        print("✅ تم إنشاء جميع الجداول بنجاح!")
        return True
        
    except Exception as e:
        print(f"❌ خطأ في تهيئة قاعدة البيانات: {str(e)}")
        return False

def require_api_key(f):
    """ديكوريتر للتحقق من API Key"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # التأكد من وجود الجداول قبل المتابعة
        init_db()
        
        api_key = request.headers.get('Authorization')
        if not api_key:
            return jsonify({'success': False, 'message': 'API Key مطلوب'}), 401
        
        if api_key.startswith('Bearer '):
            api_key = api_key.replace('Bearer ', '')
        
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            # استرجاع جميع الحقول الضرورية للمتجر
            cursor.execute('SELECT id, name, email, phone, api_key, is_active FROM merchants WHERE api_key = %s', (api_key,))
            result = cursor.fetchone()
            cursor.close()
            conn.close()
            
            if not result:
                return jsonify({'success': False, 'message': 'API Key غير صحيح'}), 401
            
            # تحويل النتيجة إلى dictionary
            merchant = {
                'id': result[0],
                'name': result[1],
                'email': result[2],
                'phone': result[3] if result[3] else '',
                'api_key': result[4],
                'is_active': result[5]
            }
            
            if not merchant['is_active']:
                return jsonify({'success': False, 'message': 'المتجر معطل'}), 403
            
            # إضافة معلومات المتجر للطلب
            request.merchant = merchant
            return f(*args, **kwargs)
            
        except Exception as e:
            print(f"❌ خطأ في التحقق من API Key: {e}")
            return jsonify({'success': False, 'message': f'خطأ في النظام: {str(e)}'}), 500
    
    return decorated_function

def generate_member_id():
    """توليد رقم عضوية فريد"""
    random_numbers = ''.join([str(random.randint(0, 9)) for _ in range(7)])
    return f"LA-ROJ{random_numbers}"

# دوال فحص/إنشاء الجداول
REQUIRED_TABLES = {
    'users': '''CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        member_id TEXT UNIQUE NOT NULL,
        full_name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        phone TEXT UNIQUE NOT NULL,
        birth_date DATE NOT NULL,
        password TEXT NOT NULL,
        points INTEGER DEFAULT 0,
        is_verified BOOLEAN DEFAULT FALSE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''',
    'merchants': '''CREATE TABLE IF NOT EXISTS merchants (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        api_key TEXT UNIQUE NOT NULL,
        email TEXT,
        phone TEXT,
        is_active BOOLEAN DEFAULT TRUE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''',
    'verification_codes': '''CREATE TABLE IF NOT EXISTS verification_codes (
        id SERIAL PRIMARY KEY,
        email TEXT NOT NULL,
        phone TEXT,
        member_id TEXT,
        code TEXT NOT NULL,
        code_type TEXT NOT NULL,
        expires_at TIMESTAMP NOT NULL,
        is_used BOOLEAN DEFAULT FALSE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''',
    'transactions': '''CREATE TABLE IF NOT EXISTS transactions (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL,
        merchant_id INTEGER,
        points INTEGER NOT NULL,
        transaction_type TEXT NOT NULL,
        description TEXT,
        verification_code TEXT,
        status TEXT DEFAULT 'pending',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users (id),
        FOREIGN KEY (merchant_id) REFERENCES merchants (id)
    )''',
    'payment_verifications': '''CREATE TABLE IF NOT EXISTS payment_verifications (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL,
        merchant_id INTEGER,
        amount INTEGER NOT NULL,
        verification_code TEXT NOT NULL,
        expires_at TIMESTAMP NOT NULL,
        is_used BOOLEAN DEFAULT FALSE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users (id),
        FOREIGN KEY (merchant_id) REFERENCES merchants (id)
    )'''
}

def ensure_tables(verbose=True):
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public'")
        existing = {r['table_name'] if isinstance(r, dict) else r[0] for r in cur.fetchall()}
        created = []
        for name, ddl in REQUIRED_TABLES.items():
            if name not in existing:
                cur.execute(ddl)
                created.append(name)
        if created:
            conn.commit()
        cur.close(); conn.close()
        if verbose:
            print(f"🛠️ ensure_tables: created={created} existing={existing}")
        return True, created
    except Exception as e:
        print(f"❌ ensure_tables error: {e}")
        return False, []

# استبدال init_database باستدعاء ensure_tables في بدء التشغيل (يظل الاسم متاح للتوافق)

def init_database():
    ok, _ = ensure_tables()
    return ok

def test_db_connection():
    """اختبار الاتصال بقاعدة البيانات"""
    try:
        conn = get_db_connection()
        if not conn:
            return "❌ فشل في الاتصال بقاعدة البيانات"
        
        cursor = conn.cursor()
        cursor.execute("SELECT version()")
        db_version = cursor.fetchone()[0]
        cursor.close()
        conn.close()
        
        return f"""
        <html dir="rtl">
        <body style="font-family: Arial; margin: 40px;">
            <h2>✅ اختبار اتصال قاعدة البيانات</h2>
            <p><strong>حالة الاتصال:</strong> نجح ✅</p>
            <p><strong>إصدار PostgreSQL:</strong> {db_version}</p>
            <a href="/setup_database" style="background: #28a745; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px;">إنشاء الجداول</a>
            <a href="/" style="background: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; margin-left: 10px;">الصفحة الرئيسية</a>
        </body>
        </html>
        """
    except Exception as e:
        return f"❌ خطأ: {str(e)}"

@app.route('/recreate_tables')
def recreate_tables():
    """إعادة إنشاء جميع الجداول من جديد"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # حذف الجداول بالترتيب الصحيح (عكس إنشائها)
        cursor.execute('DROP TABLE IF EXISTS payment_verifications CASCADE')
        cursor.execute('DROP TABLE IF EXISTS transactions CASCADE')  
        cursor.execute('DROP TABLE IF EXISTS merchants CASCADE')
        cursor.execute('DROP TABLE IF EXISTS verification_codes CASCADE')
        cursor.execute('DROP TABLE IF EXISTS users CASCADE')
        
        print("✅ تم حذف الجداول القديمة")
        
        # إعادة إنشاء الجداول
        init_database()
        
        conn.close()
        
        return f"""
        <!DOCTYPE html>
        <html dir="rtl" lang="ar">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>إعادة إنشاء الجداول</title>
            <style>
                body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; margin: 40px; background: #f5f5f5; }}
                .container {{ max-width: 800px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }}
                .success {{ color: #28a745; font-size: 24px; margin-bottom: 20px; }}
                .btn {{ display: inline-block; background: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; margin: 5px; }}
                .btn-success {{ background: #28a745; }}
                .btn-warning {{ background: #ffc107; color: #212529; }}
            </style>
        </head>
        <body>
            <div class="container">
                <h1>🎉 تم إعادة إنشاء جميع الجداول بنجاح!</h1>
                
                <div class="success">✅ تم حذف الجداول القديمة وإنشاء جداول جديدة مع بيانات تجريبية</div>
                
                <div style="background: #d1ecf1; padding: 15px; border-radius: 5px; margin: 20px 0;">
                    <strong>📋 الجداول المنشأة:</strong><br>
                    • users - جدول المستخدمين<br>
                    • verification_codes - رموز التحقق<br>
                    • merchants - جدول المتاجر<br>
                    • transactions - جدول المعاملات<br>
                    • payment_verifications - رموز تحقق الدفع
                </div>
                
                <div style="background: #fff3cd; padding: 15px; border-radius: 5px; margin: 20px 0;">
                    <strong>🧪 بيانات تجريبية:</strong><br>
                    • متجر تجريبي مع API key<br>
                    • مستخدم تجريبي: test@example.com / 123456<br>
                    • 500 نقطة للمستخدم التجريبي
                </div>
                
                <div style="margin-top: 30px; text-align: center;">
                    <a href="/" class="btn">🏠 الصفحة الرئيسية</a>
                    <a href="/merchants" class="btn btn-success">🏪 إدارة المتاجر</a>
                    <a href="/payment" class="btn btn-warning">💳 اختبار الدفع</a>
                </div>
            </div>
        </body>
        </html>
        """
        
    except Exception as e:
        return f"""
        <html dir="rtl">
        <body style="font-family: Arial; margin: 40px; background: #f8f9fa;">
            <div style="max-width: 600px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px;">
                <h1 style="color: #dc3545;">❌ خطأ في إعادة إنشاء الجداول</h1>
                <div style="background: #f8d7da; padding: 15px; border-radius: 5px; color: #721c24;">
                    <strong>تفاصيل الخطأ:</strong><br>
                    {str(e)}
                </div>
                <div style="margin-top: 20px;">
                    <a href="/" style="background: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px;">العودة للصفحة الرئيسية</a>
                </div>
            </div>
        </body>
        </html>
        """, 500

@app.route('/check_api_key/<api_key>')
def check_api_key(api_key):
    """فحص حالة API Key معين"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # البحث عن API Key
        cursor.execute('SELECT id, name, email, api_key, is_active FROM merchants WHERE api_key = %s', (api_key,))
        merchant = cursor.fetchone()
        
        # عرض جميع المتاجر أيضاً للمقارنة
        cursor.execute('SELECT id, name, email, api_key, is_active FROM merchants ORDER BY id')
        all_merchants = cursor.fetchall()
        
        cursor.close()
        conn.close()
        
        result_html = f"""
        <!DOCTYPE html>
        <html dir="rtl" lang="ar">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>فحص API Key</title>
            <style>
                body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; margin: 40px; background: #f5f5f5; }}
                .container {{ max-width: 900px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }}
                .found {{ color: #28a745; background: #d4edda; padding: 15px; border-radius: 5px; margin: 15px 0; }}
                .not-found {{ color: #dc3545; background: #f8d7da; padding: 15px; border-radius: 5px; margin: 15px 0; }}
                .merchant {{ background: #f8f9fa; padding: 15px; margin: 10px 0; border-radius: 5px; border-left: 4px solid #007bff; }}
                .api-key {{ font-family: monospace; background: #fff3cd; padding: 5px; border-radius: 3px; word-break: break-all; }}
                table {{ width: 100%; border-collapse: collapse; margin: 20px 0; }}
                th, td {{ padding: 10px; border: 1px solid #ddd; text-align: right; }}
                th {{ background: #f8f9fa; }}
                .btn {{ background: #007bff; color: white; padding: 8px 16px; text-decoration: none; border-radius: 4px; margin: 5px; }}
            </style>
        </head>
        <body>
            <div class="container">
                <h1>🔍 فحص API Key</h1>
                
                <h2>🔑 API Key المطلوب فحصه:</h2>
                <div class="api-key">{api_key}</div>
        """
        
        if merchant:
            result_html += f"""
                <div class="found">
                    <h3>✅ تم العثور على المتجر!</h3>
                    <strong>🏪 اسم المتجر:</strong> {merchant['name']}<br>
                    <strong>📧 الإيميل:</strong> {merchant['email']}<br>
                    <strong>🆔 المعرف:</strong> {merchant['id']}<br>
                    <strong>📊 الحالة:</strong> {'نشط ✅' if merchant['is_active'] else 'معطل ❌'}<br>
                </div>
            """
        else:
            result_html += f"""
                <div class="not-found">
                    <h3>❌ لم يتم العثور على API Key!</h3>
                    <p>هذا المفتاح غير موجود في قاعدة البيانات</p>
                </div>
            """
        
        result_html += """
                <h2>📋 جميع المتاجر الموجودة:</h2>
                <table>
                    <thead>
                        <tr>
                            <th>المعرف</th>
                            <th>اسم المتجر</th>
                            <th>الإيميل</th>
                            <th>API Key</th>
                            <th>الحالة</th>
                        </tr>
                    </thead>
                    <tbody>
        """
        
        for m in all_merchants:
            status = 'نشط ✅' if m['is_active'] else 'معطل ❌'
            highlight = 'style="background: #fff3cd;"' if m['api_key'] == api_key else ''
            result_html += f"""
                        <tr {highlight}>
                            <td>{m['id']}</td>
                            <td>{m['name']}</td>
                            <td>{m['email']}</td>
                            <td><span class="api-key">{m['api_key']}</span></td>
                            <td>{status}</td>
                        </tr>
            """
        
        result_html += f"""
                    </tbody>
                </table>
                
                <div style="margin-top: 30px; text-align: center;">
                    <a href="/merchants" class="btn">🏪 إدارة المتاجر</a>
                    <a href="/force_create_merchants" class="btn">🔧 إعادة إنشاء المتاجر</a>
                    <a href="/" class="btn">🏠 الصفحة الرئيسية</a>
                </div>
                
                <div style="margin-top: 20px; padding: 15px; background: #e3f2fd; border-radius: 5px;">
                    <strong>💡 نصائح لحل المشكلة:</strong><br>
                    1. تأكد من نسخ API Key بالكامل بدون مسافات<br>
                    2. تحقق من أن المتجر نشط (is_active = true)<br>
                    3. إذا لم يكن موجوداً، قم بإنشاء متجر جديد<br>
                    4. استخدم API Key من الجدول أعلاه
                </div>
            </div>
        </body>
        </html>
        """
        
        return result_html
        
    except Exception as e:
        return f"""
        <html dir="rtl">
        <body style="font-family: Arial; margin: 40px; background: #f8f9fa;">
            <div style="max-width: 600px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px;">
                <h1 style="color: #dc3545;">❌ خطأ في فحص API Key</h1>
                <div style="background: #f8d7da; padding: 15px; border-radius: 5px; color: #721c24;">
                    <strong>تفاصيل الخطأ:</strong><br>
                    {str(e)}
                </div>
            </div>
        </body>
        </html>
        """, 500

@app.route('/force_create_merchants')
def force_create_merchants():
    """إعادة إنشاء جداول المتاجر بالقوة"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # حذف الجداول إذا كانت موجودة (بترتيب معكوس للتبعيات)
        cursor.execute('DROP TABLE IF EXISTS payment_verifications CASCADE')
        cursor.execute('DROP TABLE IF EXISTS transactions CASCADE') 
        cursor.execute('DROP TABLE IF EXISTS merchants CASCADE')
        
        # إعادة إنشاء جدول المتاجر
        cursor.execute('''
            CREATE TABLE merchants (
                id SERIAL PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                email VARCHAR(255) UNIQUE,
                phone VARCHAR(20),
                api_key VARCHAR(255) UNIQUE NOT NULL,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # إعادة إنشاء جدول المعاملات
        cursor.execute('''
            CREATE TABLE transactions (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL,
                merchant_id INTEGER,
                points INTEGER NOT NULL,
                transaction_type VARCHAR(20) NOT NULL,
                description TEXT,
                verification_code VARCHAR(10),
                status VARCHAR(20) DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id),
                FOREIGN KEY (merchant_id) REFERENCES merchants (id)
            )
        ''')
        
        # إعادة إنشاء جدول تحقق المدفوعات
        cursor.execute('''
            CREATE TABLE payment_verifications (
                id SERIAL PRIMARY KEY,
                email VARCHAR(255) NOT NULL,
                verification_code VARCHAR(10) NOT NULL,
                amount INTEGER NOT NULL,
                merchant_id INTEGER REFERENCES merchants(id),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP NOT NULL,
                is_used BOOLEAN DEFAULT FALSE
            )
        ''')
        
        # إضافة متاجر تجريبية
        import secrets
        import string
        
        def generate_api_key():
            alphabet = string.ascii_letters + string.digits
            return ''.join(secrets.choice(alphabet) for _ in range(32))
        
        api_key1 = generate_api_key()
        api_key2 = generate_api_key()
        
        cursor.execute('''
            INSERT INTO merchants (name, email, phone, api_key, is_active)
            VALUES (%s, %s, %s, %s, %s)
        ''', ('متجر روجر الرئيسي', 'admin@roger-store.com', '0501111111', api_key1, True))
        
        cursor.execute('''
            INSERT INTO merchants (name, email, phone, api_key, is_active)
            VALUES (%s, %s, %s, %s, %s)
        ''', ('متجر الأحذية الذهبية', 'shoes@example.com', '0502222222', api_key2, True))
        
        conn.commit()
        
        # الحصول على قائمة المتاجر
        cursor.execute('SELECT id, name, email, api_key, is_active FROM merchants ORDER BY id')
        merchants = cursor.fetchall()
        
        cursor.close()
        conn.close()
        
        merchants_html = ""
        for merchant in merchants:
            merchants_html += f"""
            <div style="background: #f8f9fa; padding: 15px; margin: 10px 0; border-radius: 5px;">
                <strong>🏪 {merchant[1]}</strong><br>
                📧 {merchant[2]}<br>
                🔑 <code style="background: #fff3cd; padding: 2px 5px; border-radius: 3px; font-family: monospace;">{merchant[3]}</code><br>
                📊 الحالة: {'✅ نشط' if merchant[4] else '❌ معطل'}
            </div>
            """
        
        return f"""
        <!DOCTYPE html>
        <html dir="rtl" lang="ar">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>إعادة إنشاء جداول المتاجر</title>
            <style>
                body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; margin: 40px; background: #f5f5f5; }}
                .container {{ max-width: 800px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }}
                .success {{ color: #28a745; font-size: 24px; margin-bottom: 20px; }}
                .btn {{ display: inline-block; background: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; margin: 5px; }}
                .btn-success {{ background: #28a745; }}
                .btn-warning {{ background: #ffc107; color: #212529; }}
                code {{ background: #f8f9fa; padding: 2px 4px; border-radius: 3px; font-family: monospace; }}
            </style>
        </head>
        <body>
            <div class="container">
                <h1>🎉 تم إعادة إنشاء جداول المتاجر بنجاح!</h1>
                
                <div class="success">✅ تم حذف وإعادة إنشاء جميع الجداول</div>
                
                <h2>🏪 المتاجر المنشأة ({len(merchants)}):</h2>
                {merchants_html}
                
                <div style="background: #d1ecf1; padding: 15px; border-radius: 5px; margin: 20px 0;">
                    <strong>💡 لاختبار API:</strong><br>
                    1. انسخ أي API Key من أعلاه<br>
                    2. استخدمه في Header: <code>Authorization: Bearer API_KEY</code><br>
                    3. جرب الآن: <code>/api/user_points</code>, <code>/api/start_payment</code><br>
                    4. تحقق من أن API يعمل بشكل صحيح
                </div>
                
                <div style="margin-top: 30px; text-align: center;">
                    <a href="/" class="btn">🏠 الصفحة الرئيسية</a>
                    <a href="/merchants" class="btn btn-success">🏪 إدارة المتاجر</a>
                    <a href="/payment" class="btn btn-warning">💳 اختبار الدفع</a>
                </div>
            </div>
        </body>
        </html>
        """
        
    except Exception as e:
        return f"""
        <html dir="rtl">
        <body style="font-family: Arial; margin: 40px; background: #f8f9fa;">
            <div style="max-width: 600px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px;">
                <h1 style="color: #dc3545;">❌ خطأ في إعادة إنشاء الجداول</h1>
                <div style="background: #f8d7da; padding: 15px; border-radius: 5px; color: #721c24;">
                    <strong>تفاصيل الخطأ:</strong><br>
                    {str(e)}
                </div>
                <div style="margin-top: 20px;">
                    <a href="/" style="background: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px;">العودة للصفحة الرئيسية</a>
                </div>
            </div>
        </body>
        </html>
        """, 500

@app.route('/fix_merchants')
def fix_merchants_table():
    """إصلاح سريع لجدول المتاجر"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # إنشاء جدول المتاجر إذا لم يكن موجوداً
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS merchants (
                id SERIAL PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                email VARCHAR(255) UNIQUE NOT NULL,
                phone VARCHAR(20),
                api_key VARCHAR(255) UNIQUE NOT NULL,
                is_active BOOLEAN DEFAULT TRUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # إنشاء جدول تحقق المدفوعات
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS payment_verifications (
                id SERIAL PRIMARY KEY,
                email VARCHAR(255) NOT NULL,
                verification_code VARCHAR(10) NOT NULL,
                amount INTEGER NOT NULL,
                merchant_id INTEGER REFERENCES merchants(id),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP NOT NULL,
                is_used BOOLEAN DEFAULT FALSE
            )
        ''')
        
        # إنشاء الفهارس
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_merchants_api_key ON merchants(api_key)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_payment_verifications_email ON payment_verifications(email)')
        
        # التحقق من وجود متاجر
        cursor.execute('SELECT COUNT(*) FROM merchants')
        merchants_count = cursor.fetchone()[0]
        
        if merchants_count == 0:
            # توليد مفاتيح API
            import secrets
            import string
            
            def generate_api_key():
                alphabet = string.ascii_letters + string.digits
                return ''.join(secrets.choice(alphabet) for _ in range(32))
            
            # إضافة متاجر تجريبية
            api_key1 = generate_api_key()
            api_key2 = generate_api_key()
            
            cursor.execute('''
                INSERT INTO merchants (name, email, phone, api_key, is_active)
                VALUES (%s, %s, %s, %s, %s)
            ''', ('متجر روجر الرئيسي', 'admin@roger-store.com', '0501111111', api_key1, True))
            
            cursor.execute('''
                INSERT INTO merchants (name, email, phone, api_key, is_active)
                VALUES (%s, %s, %s, %s, %s)
            ''', ('متجر الأحذية الذهبية', 'shoes@example.com', '0502222222', api_key2, True))
        
        conn.commit()
        
        # الحصول على قائمة المتاجر
        cursor.execute('SELECT id, name, email, api_key, is_active FROM merchants ORDER BY id')
        merchants = cursor.fetchall()
        
        cursor.close()
        conn.close()
        
        merchants_html = ""
        for merchant in merchants:
            merchants_html += f"""
            <div style="background: #f8f9fa; padding: 15px; margin: 10px 0; border-radius: 5px;">
                <strong>🏪 {merchant[1]}</strong><br>
                📧 {merchant[2]}<br>
                🔑 <code style="background: #fff3cd; padding: 2px 5px; border-radius: 3px; font-family: monospace;">{merchant[3]}</code><br>
                📊 الحالة: {'✅ نشط' if merchant[4] else '❌ معطل'}
            </div>
            """
        
        return f"""
        <!DOCTYPE html>
        <html dir="rtl" lang="ar">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>إصلاح جداول المتاجر</title>
            <style>
                body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; margin: 40px; background: #f5f5f5; }}
                .container {{ max-width: 800px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }}
                .success {{ color: #28a745; font-size: 24px; margin-bottom: 20px; }}
                .btn {{ display: inline-block; background: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; margin: 5px; }}
                .btn-success {{ background: #28a745; }}
                .btn-warning {{ background: #ffc107; color: #212529; }}
                code {{ background: #f8f9fa; padding: 2px 4px; border-radius: 3px; font-family: monospace; }}
            </style>
        </head>
        <body>
            <div class="container">
                <h1>🎉 تم إصلاح جداول المتاجر بنجاح!</h1>
                
                <div class="success">✅ تم التأكد من إنشاء جميع الجداول المطلوبة</div>
                
                <h2>🏪 المتاجر المتاحة ({len(merchants)}):</h2>
                {merchants_html}
                
                <div style="background: #d1ecf1; padding: 15px; border-radius: 5px; margin: 20px 0;">
                    <strong>💡 لاختبار API:</strong><br>
                    1. انسخ أي API Key من أعلاه<br>
                    2. استخدمه في Header: <code>Authorization: Bearer API_KEY</code><br>
                    3. جرب الآن: <code>/api/user_points</code>, <code>/api/start_payment</code><br>
                    4. تحقق من أن API يعمل بشكل صحيح
                </div>
                
                <div style="margin-top: 30px; text-align: center;">
                    <a href="/" class="btn">🏠 الصفحة الرئيسية</a>
                    <a href="/admin" class="btn btn-success">⚙️ لوحة الإدارة</a>
                    <a href="/payment" class="btn btn-warning">💳 اختبار الدفع</a>
                    <a href="/merchants" class="btn" style="background: #6f42c1;">🏪 إدارة المتاجر</a>
                </div>
            </div>
        </body>
        </html>
        """
        
    except Exception as e:
        return f"""
        <html dir="rtl">
        <body style="font-family: Arial; margin: 40px; background: #f8f9fa;">
            <div style="max-width: 600px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px;">
                <h1 style="color: #dc3545;">❌ خطأ في إعادة إنشاء الجداول</h1>
                <div style="background: #f8d7da; padding: 15px; border-radius: 5px; color: #721c24;">
                    <strong>تفاصيل الخطأ:</strong><br>
                    {str(e)}
                </div>
                <div style="margin-top: 20px;">
                    <a href="/" style="background: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px;">العودة للصفحة الرئيسية</a>
                </div>
            </div>
        </body>
        </html>
        """, 500

@app.route('/setup_database')
def setup_database():
    """إنشاء جداول قاعدة البيانات مع البيانات التجريبية"""
    try:
        # استخدام دالة init_database المحدثة
        success = init_database()
        
        if success:
            return '''
            <html dir="rtl">
            <head>
                <meta charset="UTF-8">
                <title>إعداد قاعدة البيانات</title>
                <style>
                    body { font-family: Arial, sans-serif; margin: 50px; background: #f5f5f5; }
                    .success { background: #d4edda; color: #155724; padding: 20px; border-radius: 10px; text-align: center; }
                    .btn { display: inline-block; margin: 10px; padding: 10px 20px; background: #007bff; color: white; text-decoration: none; border-radius: 5px; }
                    .btn:hover { background: #0056b3; }
                </style>
            </head>
            <body>
                <div class="success">
                    <h2>✅ تم إعداد قاعدة البيانات بنجاح!</h2>
                    <p>تم إنشاء جميع الجداول والبيانات التجريبية</p>
                    <a href="/" class="btn">الذهاب للصفحة الرئيسية</a>
                    <a href="/payment" class="btn">اختبار صفحة الدفع</a>
                    <a href="/admin/merchants" class="btn">إدارة المتاجر</a>
                </div>
            </body>
            </html>
            '''
        else:
            return '''
            <html dir="rtl">
            <head>
                <meta charset="UTF-8">
                <title>خطأ في الإعداد</title>
                <style>
                    body { font-family: Arial, sans-serif; margin: 50px; background: #f5f5f5; }
                    .error { background: #f8d7da; color: #721c24; padding: 20px; border-radius: 10px; text-align: center; }
                    .btn { display: inline-block; margin: 10px; padding: 10px 20px; background: #dc3545; color: white; text-decoration: none; border-radius: 5px; }
                </style>
            </head>
            <body>
                <div class="error">
                    <h2>❌ فشل في إعداد قاعدة البيانات</h2>
                    <p>تحقق من logs للمزيد من التفاصيل</p>
                    <a href="/" class="btn">العودة للصفحة الرئيسية</a>
                </div>
            </body>
            </html>
            '''
            
    except Exception as e:
        error_msg = str(e)
        return f'''
        <html dir="rtl">
        <head>
            <meta charset="UTF-8">
            <title>خطأ في إعداد قاعدة البيانات</title>
            <style>
                body {{ font-family: Arial, sans-serif; margin: 50px; background: #f5f5f5; }}
                .error {{ background: #f8d7da; color: #721c24; padding: 20px; border-radius: 10px; }}
                .btn {{ display: inline-block; margin: 10px; padding: 10px 20px; background: #dc3545; color: white; text-decoration: none; border-radius: 5px; }}
            </style>
        </head>
        <body>
            <div class="error">
                <h2>❌ خطأ في إعداد قاعدة البيانات</h2>
                <p><strong>تفاصيل الخطأ:</strong></p>
                <pre>{error_msg}</pre>
                <a href="/" class="btn">العودة للصفحة الرئيسية</a>
            </div>
        </body>
        </html>
        ''', 500

# Routes الأساسية

@app.route('/test_db')
def test_db():
    """اختبار الاتصال بقاعدة البيانات"""
    try:
        conn = get_db_connection()
        if not conn:
            return "❌ فشل في الاتصال بقاعدة البيانات"
        
        cursor = conn.cursor()
        cursor.execute("SELECT version()")
        db_version = cursor.fetchone()[0]
        cursor.close()
        conn.close()
        
        return f"""
        <html dir="rtl">
        <body style="font-family: Arial; margin: 40px;">
            <h2>✅ اختبار اتصال قاعدة البيانات</h2>
            <p><strong>حالة الاتصال:</strong> نجح ✅</p>
            <p><strong>إصدار PostgreSQL:</strong> {db_version}</p>
            <a href="/setup_database" style="background: #28a745; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px;">إنشاء الجداول</a>
            <a href="/" style="background: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; margin-left: 10px;">الصفحة الرئيسية</a>
        </body>
        </html>
        """
    except Exception as e:
        return f"❌ خطأ: {str(e)}"

# ============= دوال مساعدة =============
# ملاحظة: يتم استيراد send_verification_code و generate_verification_code من email_service.py في بداية الملف

# ============= Routes =============

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/login')
def login():
    return render_template('login.html')

@app.route('/test-static')
def test_static():
    """اختبار الملفات الثابتة"""
    import glob
    static_files = glob.glob(os.path.join(app.static_folder, '*'))
    template_files = glob.glob(os.path.join(app.template_folder, '*'))
    
    return f"""
    <h2>Static Folder: {app.static_folder}</h2>
    <p>Files: {static_files}</p>
    
    <h2>Template Folder: {app.template_folder}</h2>
    <p>Files: {template_files}</p>
    
    <h2>Test Image:</h2>
    <img src="/static/roger-burger-logo.png" alt="Test Image" style="max-width: 200px;">
    
    <h2>Base Directory: {BASE_DIR}</h2>
    """

@app.route('/check_availability', methods=['POST'])
def check_availability():
    """التحقق من توفر الإيميل ورقم الهاتف"""
    try:
        data = request.json
        email = data.get('email', '').strip().lower()
        phone = data.get('phone', '').strip()
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        result = {'email_available': True, 'phone_available': True}
        
        if email:
            cursor.execute('SELECT id FROM users WHERE email = %s', (email,))
            if cursor.fetchone():
                result['email_available'] = False
        
        if phone:
            cursor.execute('SELECT id FROM users WHERE phone = %s', (phone,))
            if cursor.fetchone():
                result['phone_available'] = False
        
        conn.close()
        return jsonify(result)
    
    except Exception as e:
        return jsonify({'error': str(e)})

@app.route('/send_register_code', methods=['POST'])
def send_register_code():
    """إرسال رمز التحقق للتسجيل"""
    try:
        data = request.json
        email = data.get('email', '').strip().lower()
        
        if not email:
            return jsonify({'success': False, 'message': 'الإيميل مطلوب'})
        
        # ✅ التحقق من صحة صيغة البريد الإلكتروني
        import re
        email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
        if not re.match(email_pattern, email):
            return jsonify({'success': False, 'message': 'يرجى إدخال بريد إلكتروني صحيح (مثل: example@gmail.com)'})
        
        # توليد رمز التحقق
        code = generate_verification_code()
        expires_at = datetime.now() + timedelta(minutes=10)
        
        # حفظ الرمز في قاعدة البيانات
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # حذف الرموز المنتهية الصلاحية
        cursor.execute('DELETE FROM verification_codes WHERE expires_at < %s AND email = %s', 
                      (datetime.now(), email))
        
        cursor.execute('''
            INSERT INTO verification_codes (email, code, code_type, expires_at)
            VALUES (%s, %s, 'register', %s)
        ''', (email, code, expires_at))
        
        conn.commit()
        conn.close()
        
        # إرسال الرمز عبر الإيميل
        if send_verification_code(email, code, 'register').get('success'):
            return jsonify({'success': True, 'message': 'تم إرسال رمز التحقق إلى إيميلك'})
        else:
            return jsonify({'success': False, 'message': 'حدث خطأ في إرسال الإيميل'})
    
    except Exception as e:
        return jsonify({'success': False, 'message': f'حدث خطأ: {str(e)}'})

@app.route('/verify_register_code', methods=['POST'])
def verify_register_code():
    """التحقق من رمز التسجيل وإنشاء الحساب"""
    try:
        data = request.json
        email = data.get('email', '').strip().lower()
        code = data.get('code', '').strip()
        full_name = data.get('full_name', '').strip()
        phone = data.get('phone', '').strip()
        birth_date = data.get('birth_date', '').strip()
        password = data.get('password', '')
        referred_by = data.get('referred_by', '').strip().upper()  # 🎁 كود الإحالة
        
        # التحقق من الرمز
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT id FROM verification_codes 
            WHERE email = %s AND code = %s AND code_type = 'register' 
            AND expires_at > %s AND is_used = FALSE
        ''', (email, code, datetime.now()))
        
        verification = cursor.fetchone()
        
        if not verification:
            conn.close()
            return jsonify({'success': False, 'message': 'رمز التحقق غير صحيح أو منتهي الصلاحية'})
        
        # تشفير كلمة المرور
        hashed_password = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())
        
        # توليد رقم عضوية فريد
        member_id = generate_member_id()
        while True:
            cursor.execute('SELECT id FROM users WHERE member_id = %s', (member_id,))
            if not cursor.fetchone():
                break
            member_id = generate_member_id()
        
        # توليد كود إحالة
        referral_code = f"RB{email.split('@')[0][:4].upper()}{random.randint(1000, 9999)}"
        
        # إنشاء الحساب مع بيانات المحفظة + كود الإحالة
        cursor.execute('''
            INSERT INTO users (member_id, full_name, email, phone, birth_date, password, is_verified, 
                             points, loyalty_tier, referral_code, referred_by, total_spent)
            VALUES (%s, %s, %s, %s, %s, %s, TRUE, 50, 'نحاسي', %s, %s, 0.00)
        ''', (member_id, full_name, email, phone, birth_date, hashed_password.decode('utf-8'), referral_code, referred_by if referred_by else None))
        
        # الحصول على ID المستخدم الجديد
        cursor.execute('SELECT id FROM users WHERE email = %s', (email,))
        new_user = cursor.fetchone()
        new_user_id = new_user['id']
        
        # تحديث حالة الرمز إلى مستخدم
        cursor.execute('UPDATE verification_codes SET is_used = TRUE WHERE id = %s', (verification['id'],))
        
        conn.commit()
        conn.close()  # ✅ إغلاق الاتصال قبل معالجة الإحالة
        
        # 🎁 معالجة مكافأة الإحالة
        if referred_by:
            try:
                print(f"🎯 بدء معالجة مكافأة الإحالة: {referred_by}")
                result = process_referral_reward(referred_by, new_user_id, email, full_name)
                if result:
                    print(f"✅ تمت معالجة مكافأة الإحالة بنجاح: {referred_by}")
                else:
                    print(f"⚠️ فشلت معالجة مكافأة الإحالة: {referred_by}")
            except Exception as e:
                print(f"❌ خطأ في معالجة مكافأة الإحالة: {e}")
                import traceback
                traceback.print_exc()
        
        # إضافة حركة نقاط ترحيبية
        try:
            cursor.execute('''
                INSERT INTO point_transactions (user_email, points, transaction_type, reason, expires_at)
                VALUES (%s, 50, 'bonus', 'مكافأة الترحيب', %s)
            ''', (email, datetime.now() + timedelta(days=365)))
            print(f"✅ تم إضافة نقاط الترحيب للمستخدم: {email}")
        except Exception as e:
            print(f"⚠️ فشل في إضافة نقاط الترحيب: {e}")
        
        conn.close()
        
        # إرسال إيميل ترحيبي مع بيانات الحساب
        try:
            from email_service import send_verification_code
            user_data = {
                'member_id': member_id,
                'full_name': full_name,
                'email': email,
                'phone': phone,
                'points': 0
            }
            send_verification_code(email, "", "user_created", user_data)
            print(f"✅ تم إرسال إيميل ترحيبي إلى: {email}")
        except Exception as e:
            print(f"⚠️ فشل في إرسال الإيميل الترحيبي: {e}")
        
        # إعداد محفظة الولاء للمستخدم الجديد
        try:
            wallet = RogerWalletNew(conn)
            wallet_result = wallet.setup_new_user_wallet(email)
            print(f"✅ تم إعداد محفظة الولاء للمستخدم: {email}")
        except Exception as e:
            print(f"⚠️ فشل في إعداد المحفظة: {e}")
        
        return jsonify({
            'success': True,
            'message': f'تم إنشاء حسابك بنجاح! رقم العضوية الخاص بك: {member_id}',
            'member_id': member_id
        })
    
    except psycopg2.IntegrityError:
        return jsonify({'success': False, 'message': 'الإيميل أو رقم الهاتف مستخدم مسبقاً'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'حدث خطأ: {str(e)}'})

@app.route('/send_login_code', methods=['POST'])
def send_login_code():
    """إرسال رمز تسجيل الدخول"""
    try:
        data = request.json
        login_field = data.get('login_field', '').strip()
        password = data.get('password', '')
        
        print(f"🔐 محاولة إرسال رمز تسجيل الدخول:")
        print(f"   - login_field: {login_field}")
        print(f"   - password length: {len(password) if password else 0}")
        
        if not login_field or not password:
            return jsonify({'success': False, 'message': 'يرجى ملء جميع الحقول'})
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # البحث عن المستخدم
        user = None
        if '@' in login_field:
            print(f"🔍 البحث بالإيميل: {login_field}")
            cursor.execute('SELECT id, email, password, is_verified FROM users WHERE email = %s', (login_field.lower(),))
            user = cursor.fetchone()
        elif login_field.startswith('LA-ROJ'):
            print(f"🔍 البحث برقم العضوية: {login_field}")
            cursor.execute('SELECT id, email, password, is_verified FROM users WHERE member_id = %s', (login_field,))
            user = cursor.fetchone()
        else:
            print(f"🔍 البحث برقم الهاتف: {login_field}")
            cursor.execute('SELECT id, email, password, is_verified FROM users WHERE phone = %s', (login_field,))
            user = cursor.fetchone()
        
        if not user:
            print("❌ المستخدم غير موجود")
            conn.close()
            return jsonify({'success': False, 'message': 'المستخدم غير موجود'})
        
        print(f"✅ تم العثور على المستخدم: {user['email']}")
        
        if not user['is_verified']:  # غير مفعل
            print("❌ الحساب غير مفعل")
            conn.close()
            return jsonify({'success': False, 'message': 'الحساب غير مفعل'})
        
        # التحقق من كلمة المرور
        if not bcrypt.checkpw(password.encode('utf-8'), user['password'].encode('utf-8')):
            print("❌ كلمة المرور غير صحيحة")
            conn.close()
            return jsonify({'success': False, 'message': 'كلمة المرور غير صحيحة'})
        
        print("✅ كلمة المرور صحيحة")
        
        # توليد رمز تسجيل الدخول
        code = generate_verification_code()
        expires_at = datetime.now() + timedelta(minutes=5)
        
        print(f"🔢 رمز تسجيل الدخول المولد: {code}")
        
        # حذف الرموز القديمة أولاً
        cursor.execute('''
            DELETE FROM verification_codes 
            WHERE email = %s AND code_type = 'login'
        ''', (user['email'],))
        
        cursor.execute('''
            INSERT INTO verification_codes (email, code, code_type, expires_at)
            VALUES (%s, %s, 'login', %s)
        ''', (user['email'], code, expires_at))
        
        conn.commit()
        conn.close()
        
        print(f"📧 إرسال رمز التحقق إلى: {user['email']}")
        email_result = send_verification_code(user['email'], code, 'login')
        print(f"📮 نتيجة إرسال الإيميل: {email_result}")
        
        if email_result.get('success'):
            return jsonify({'success': True, 'message': 'تم إرسال رمز تسجيل الدخول إلى إيميلك'})
        else:
            return jsonify({'success': False, 'message': 'حدث خطأ في إرسال الإيميل'})
    
    except Exception as e:
        print(f"❌ خطأ في send_login_code: {str(e)}")
        return jsonify({'success': False, 'message': f'حدث خطأ: {str(e)}'})

@app.route('/verify_login_code', methods=['POST'])
def verify_login_code():
    """التحقق من رمز تسجيل الدخول"""
    try:
        data = request.json
        login_field = data.get('login_field', '').strip()
        code = data.get('code', '').strip()
        
        print(f"🔍 محاولة التحقق من رمز تسجيل الدخول:")
        print(f"   - login_field: {login_field}")
        print(f"   - code: {code}")
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # البحث عن المستخدم والحصول على الإيميل
        email = None
        user_search_result = None
        
        if '@' in login_field:
            email = login_field.lower()
            print(f"🔍 البحث بالإيميل: {email}")
            cursor.execute('SELECT id, email, member_id, full_name, points FROM users WHERE email = %s', (email,))
            user_search_result = cursor.fetchone()
        elif login_field.startswith('LA-ROJ'):
            print(f"🔍 البحث برقم العضوية: {login_field}")
            cursor.execute('SELECT id, email, member_id, full_name, points FROM users WHERE member_id = %s', (login_field,))
            user_search_result = cursor.fetchone()
            if user_search_result:
                email = user_search_result['email']
        else:
            print(f"🔍 البحث برقم الهاتف: {login_field}")
            cursor.execute('SELECT id, email, member_id, full_name, points FROM users WHERE phone = %s', (login_field,))
            user_search_result = cursor.fetchone()
            if user_search_result:
                email = user_search_result['email']
        
        if not user_search_result or not email:
            print("❌ المستخدم غير موجود")
            conn.close()
            return jsonify({'success': False, 'message': 'المستخدم غير موجود'})
        
        print(f"✅ تم العثور على المستخدم: {email}")
        
        # التحقق من الرمز
        cursor.execute('''
            SELECT id FROM verification_codes 
            WHERE email = %s AND code = %s AND code_type = 'login' 
            AND expires_at > %s AND is_used = FALSE
        ''', (email, code, datetime.now()))
        
        verification = cursor.fetchone()
        
        if not verification:
            print("❌ رمز التحقق غير صحيح أو منتهي الصلاحية")
            # طباعة جميع الرموز الموجودة للمساعدة في التشخيص
            cursor.execute('''
                SELECT code, code_type, expires_at, is_used 
                FROM verification_codes 
                WHERE email = %s 
                ORDER BY created_at DESC LIMIT 5
            ''', (email,))
            codes = cursor.fetchall()
            print(f"🔍 الرموز الموجودة للإيميل {email}:")
            for code_record in codes:
                print(f"   - رمز: {code_record[0]}, نوع: {code_record[1]}, ينتهي: {code_record[2]}, مستخدم: {code_record[3]}")
            
            conn.close()
            return jsonify({'success': False, 'message': 'رمز التحقق غير صحيح أو منتهي الصلاحية'})
        
        print("✅ رمز التحقق صحيح")
        
        # تحديث حالة الرمز
        cursor.execute('UPDATE verification_codes SET is_used = TRUE WHERE id = %s', (verification['id'],))
        
        conn.commit()
        
        # إنشاء جلسة جديدة تلقائياً
        try:
            user_agent = request.headers.get('User-Agent', '')
            ip_address = request.remote_addr
            
            device_info = parse_user_agent(user_agent)
            location = get_location_from_ip(ip_address)
            session_token = secrets.token_urlsafe(32)
            
            print(f"📍 الموقع المكتشف: {location['city']}, {location['country']}")
            
            cursor.execute('''
                INSERT INTO user_sessions 
                (user_id, session_token, device_name, device_type, browser, os, 
                 ip_address, location_city, location_country, user_agent, 
                 login_time, last_activity)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                RETURNING id
            ''', (user_search_result['id'], session_token, device_info['device_name'], 
                  device_info['device_type'], device_info['browser'], 
                  device_info['os'], ip_address, location['city'], 
                  location['country'], user_agent))
            
            session = cursor.fetchone()
            conn.commit()
            print(f"✅ تم إنشاء جلسة جديدة: {session['id']}")
        except Exception as session_error:
            print(f"⚠️ تحذير: فشل إنشاء الجلسة: {str(session_error)}")
            import traceback
            traceback.print_exc()
        
        conn.close()
        
        print(f"✅ تم تسجيل الدخول بنجاح للمستخدم: {user_search_result['full_name']}")
        
        # إنشاء JWT token للمستخدم
        user_data = {
            'id': user_search_result['id'],
            'email': email,
            'member_id': user_search_result['member_id'],
            'name': user_search_result['full_name'],
            'points': user_search_result['points']
        }
        
        token = create_jwt_token(user_data)
        
        if not token:
            return jsonify({'success': False, 'message': 'فشل إنشاء التوكن'}), 500
        
        print(f"🔐 تم إنشاء JWT token للمستخدم: {email}")
        
        return jsonify({
            'success': True,
            'message': 'تم تسجيل الدخول بنجاح',
            'token': token,  # إرجاع التوكن
            'user': {
                'id': user_search_result['id'],
                'email': email,
                'member_id': user_search_result['member_id'],
                'name': user_search_result['full_name'],
                'points': user_search_result['points']
            }
        })
    
    except Exception as e:
        return jsonify({'success': False, 'message': f'حدث خطأ: {str(e)}'})

@app.route('/send_reset_code', methods=['POST'])
def send_reset_code():
    """إرسال رمز إعادة تعيين كلمة المرور"""
    try:
        data = request.json
        reset_field = data.get('reset_field', '').strip()
        
        if not reset_field:
            return jsonify({'success': False, 'message': 'الإيميل أو رقم العضوية مطلوب'})
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # البحث عن المستخدم بالإيميل أو رقم العضوية أو الهاتف
        cursor.execute('''
            SELECT id, member_id, full_name, email FROM users 
            WHERE email = %s OR member_id = %s OR phone = %s
        ''', (reset_field.lower(), reset_field, reset_field))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'message': 'هذا الحساب غير مسجل'})
        
        email = user['email']
        
        # توليد رمز التحقق
        code = generate_verification_code()
        expires_at = datetime.now() + timedelta(minutes=10)
        
        # حفظ الرمز في قاعدة البيانات
        cursor.execute('''
            INSERT INTO verification_codes (email, code, code_type, expires_at)
            VALUES (%s, %s, %s, %s)
        ''', (email, code, 'reset', expires_at))
        
        conn.commit()
        conn.close()
        
        # إرسال الرمز عبر الإيميل
        send_result = send_verification_code(email, code, 'reset')
        if send_result.get('success'):
            return jsonify({'success': True, 'message': 'تم إرسال رمز إعادة التعيين إلى إيميلك'})
        else:
            return jsonify({'success': False, 'message': 'فشل في إرسال الإيميل، حاول مرة أخرى'})
        
    except Exception as e:
        return jsonify({'success': False, 'message': f'حدث خطأ: {str(e)}'})

@app.route('/verify_reset_code', methods=['POST'])
def verify_reset_code():
    """التحقق من رمز إعادة التعيين وتحديث كلمة المرور"""
    try:
        data = request.json
        email = data.get('email', '').strip().lower()
        code = data.get('code', '').strip()
        new_password = data.get('new_password', '').strip()
        
        if not all([email, code, new_password]):
            return jsonify({'success': False, 'message': 'جميع الحقول مطلوبة'})
        
        if len(new_password) < 6:
            return jsonify({'success': False, 'message': 'كلمة المرور يجب أن تكون 6 أحرف على الأقل'})
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # التحقق من الرمز
        cursor.execute('''
            SELECT id FROM verification_codes 
            WHERE email = %s AND code = %s AND code_type = 'reset' 
            AND expires_at > %s AND is_used = FALSE
        ''', (email, code, datetime.now()))
        
        verification = cursor.fetchone()
        
        if not verification:
            conn.close()
            return jsonify({'success': False, 'message': 'رمز التحقق غير صحيح أو منتهي الصلاحية'})
        
        # تشفير كلمة المرور الجديدة
        hashed_password = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        
        # تحديث كلمة المرور
        cursor.execute('UPDATE users SET password = %s WHERE email = %s', (hashed_password, email))
        
        # تحديث حالة الرمز
        cursor.execute('UPDATE verification_codes SET is_used = TRUE WHERE id = %s', (verification['id'],))
        
        conn.commit()
        conn.close()
        
        return jsonify({'success': True, 'message': 'تم تغيير كلمة المرور بنجاح'})
        
    except Exception as e:
        return jsonify({'success': False, 'message': f'حدث خطأ: {str(e)}'})

@app.route('/resend_code', methods=['POST'])
def resend_code():
    """إعادة إرسال رمز التحقق"""
    try:
        data = request.get_json()
        email = data.get('email')
        code_type = data.get('code_type')
        
        if not email or not code_type:
            return jsonify({'success': False, 'message': 'بيانات مطلوبة مفقودة'})
        
        # توليد رمز جديد
        code = generate_verification_code()
        expires_at = datetime.now() + timedelta(minutes=10)
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # حذف الرموز القديمة
        cursor.execute('DELETE FROM verification_codes WHERE email = %s AND code_type = %s', (email, code_type))
        
        # إدراج الرمز الجديد
        cursor.execute('''
            INSERT INTO verification_codes (email, code, code_type, expires_at)
            VALUES (%s, %s, %s, %s)
        ''', (email, code, code_type, expires_at))
        
        conn.commit()
        conn.close()
        
        # إرسال الرمز عبر البريد الإلكتروني
        if send_verification_code(email, code):
            return jsonify({'success': True, 'message': 'تم إعادة إرسال الرمز بنجاح'})
        else:
            return jsonify({'success': False, 'message': 'فشل في إرسال الرمز'})
            
    except Exception as e:
        return jsonify({'success': False, 'message': f'حدث خطأ: {str(e)}'})

@app.route('/wallet')
def wallet():
    """صفحة المحفظة - تتطلب تسجيل دخول"""
    return render_template('wallet.html')

@app.route('/wallet/<email>')
def wallet_with_email(email):
    """صفحة المحفظة مع الإيميل"""
    return render_template('wallet.html', user_email=email)

@app.route('/profile')
def profile():
    """صفحة الملف الشخصي"""
    return render_template('profile.html')

@app.route('/invite')
def invite():
    """صفحة كود الدعوة"""
    return render_template('invite.html')

@app.route('/test-wallet')
def test_wallet():
    """صفحة اختبار المحفظة"""
    return render_template('wallet.html', test_mode=True)

@app.route('/admin')
def admin():
    """لوحة الإدارة"""
    return render_template('admin.html')

@app.route('/admin/points')
def admin_points():
    """صفحة إدارة النقاط"""
    return render_template('points_admin.html')

@app.route('/merchants')
def merchants():
    """صفحة إدارة المتاجر"""
    return render_template('merchants.html')

@app.route('/payment')
def payment():
    """صفحة الدفع بالنقاط"""
    return render_template('payment.html')

@app.route('/api/customers', methods=['GET'])
def get_customers():
    """جلب جميع العملاء"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # التأكد من وجود أعمدة الحظر
        try:
            cursor.execute('''
                ALTER TABLE users 
                ADD COLUMN IF NOT EXISTS is_blocked BOOLEAN DEFAULT FALSE,
                ADD COLUMN IF NOT EXISTS block_reason TEXT,
                ADD COLUMN IF NOT EXISTS blocked_at TIMESTAMP
            ''')
            conn.commit()
        except Exception as e:
            print(f"⚠️ ملاحظة: أعمدة الحظر موجودة مسبقاً أو حدث خطأ: {e}")
        
        cursor.execute('''
            SELECT id, member_id, full_name, email, phone, birth_date, 
                   points, is_verified, created_at, referral_code,
                   COALESCE(is_blocked, FALSE) as is_blocked, 
                   block_reason
            FROM users 
            ORDER BY created_at DESC
        ''')
        
        customers = cursor.fetchall()
        
        # تحويل البيانات إلى قائمة من القواميس
        customers_list = []
        for customer in customers:
            customers_list.append({
                'id': customer['id'],
                'member_id': customer['member_id'],
                'full_name': customer['full_name'],
                'email': customer['email'],
                'phone': customer['phone'],
                'birth_date': customer['birth_date'].strftime('%Y-%m-%d') if customer['birth_date'] else '',
                'points': customer['points'],
                'is_verified': customer['is_verified'],
                'created_at': customer['created_at'].strftime('%Y-%m-%d %H:%M:%S') if customer['created_at'] else '',
                'referral_code': customer.get('referral_code', 'لا يوجد'),
                'is_blocked': customer.get('is_blocked', False),
                'block_reason': customer.get('block_reason')
            })
        
        conn.close()
        return jsonify({
            'success': True,
            'customers': customers_list,
            'total': len(customers_list)
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'خطأ في جلب البيانات: {str(e)}'
        }), 500


@app.route('/api/admin/user/<int:user_id>/full-details', methods=['GET'])
def get_user_full_details(user_id):
    """جلب التفاصيل الكاملة للمستخدم مع جميع المعاملات"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'فشل الاتصال بقاعدة البيانات'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # التأكد من وجود أعمدة الحظر
        try:
            cursor.execute('''
                ALTER TABLE users 
                ADD COLUMN IF NOT EXISTS is_blocked BOOLEAN DEFAULT FALSE,
                ADD COLUMN IF NOT EXISTS block_reason TEXT,
                ADD COLUMN IF NOT EXISTS blocked_at TIMESTAMP
            ''')
            conn.commit()
        except Exception as e:
            print(f"⚠️ ملاحظة في get_user_full_details: {e}")
        
        # 1. معلومات المستخدم الأساسية
        cursor.execute('''
            SELECT id, member_id, full_name, email, phone, birth_date, 
                   points, is_verified, created_at, referral_code, referred_by,
                   COALESCE(is_blocked, FALSE) as is_blocked, 
                   block_reason, blocked_at,
                   address, city, district, gender
            FROM users 
            WHERE id = %s
        ''', (user_id,))
        
        user = cursor.fetchone()
        if not user:
            conn.close()
            return jsonify({'success': False, 'message': 'المستخدم غير موجود'}), 404
        
        # 2. معاملات النقاط
        cursor.execute('''
            SELECT transaction_type, points, reason as description, created_at, 'point_transaction' as source
            FROM point_transactions
            WHERE user_email = %s
            ORDER BY created_at DESC
            LIMIT 50
        ''', (user['email'],))
        point_transactions = cursor.fetchall()
        
        # 3. التحويلات المرسلة
        cursor.execute('''
            SELECT t.amount, t.created_at, t.transaction_id, t.status,
                   u.full_name as recipient_name, t.recipient_id as recipient_member_id,
                   'transfer_sent' as source
            FROM point_transfers t
            LEFT JOIN users u ON t.recipient_id = u.member_id
            WHERE t.sender_id = %s
            ORDER BY t.created_at DESC
            LIMIT 50
        ''', (user['member_id'],))
        sent_transfers = cursor.fetchall()
        
        # 4. التحويلات المستلمة
        cursor.execute('''
            SELECT t.amount, t.created_at, t.transaction_id, t.status,
                   u.full_name as sender_name, t.sender_id as sender_member_id,
                   'transfer_received' as source
            FROM point_transfers t
            LEFT JOIN users u ON t.sender_id = u.member_id
            WHERE t.recipient_id = %s
            ORDER BY t.created_at DESC
            LIMIT 50
        ''', (user['member_id'],))
        received_transfers = cursor.fetchall()
        
        # 5. جلسات تسجيل الدخول (إن وجد الجدول)
        sessions = []
        try:
            cursor.execute('''
                SELECT login_time, ip_address, location, device_info
                FROM sessions
                WHERE user_id = %s
                ORDER BY login_time DESC
                LIMIT 20
            ''', (user_id,))
            sessions = cursor.fetchall()
        except Exception as e:
            print(f"⚠️ جدول sessions غير موجود أو خطأ: {e}")
            conn.rollback()  # إلغاء المعاملة الفاشلة
            sessions = []
        
        # 6. إحصائيات الإحالة
        cursor.execute('''
            SELECT COUNT(*) as total_referrals
            FROM users
            WHERE referred_by = %s
        ''', (user['referral_code'],))
        referral_stats = cursor.fetchone()
        
        conn.close()
        
        # دمج جميع المعاملات
        all_activities = []
        
        # إضافة معاملات النقاط
        for trans in point_transactions:
            all_activities.append({
                'type': trans['transaction_type'],
                'description': trans['description'],
                'amount': trans['points'],
                'date': trans['created_at'].strftime('%Y-%m-%d %H:%M:%S'),
                'category': 'نقاط',
                'icon': '⭐'
            })
        
        # إضافة التحويلات المرسلة
        for trans in sent_transfers:
            all_activities.append({
                'type': 'إرسال تحويل',
                'description': f'تحويل {trans["amount"]} نقطة إلى {trans["recipient_name"]} ({trans["recipient_member_id"]})',
                'amount': -trans['amount'],
                'date': trans['created_at'].strftime('%Y-%m-%d %H:%M:%S'),
                'transaction_id': trans['transaction_id'],
                'status': trans['status'],
                'category': 'تحويل',
                'icon': '📤'
            })
        
        # إضافة التحويلات المستلمة
        for trans in received_transfers:
            all_activities.append({
                'type': 'استلام تحويل',
                'description': f'استلام {trans["amount"]} نقطة من {trans["sender_name"]} ({trans["sender_member_id"]})',
                'amount': trans['amount'],
                'date': trans['created_at'].strftime('%Y-%m-%d %H:%M:%S'),
                'transaction_id': trans['transaction_id'],
                'status': trans['status'],
                'category': 'تحويل',
                'icon': '📥'
            })
        
        # إضافة جلسات الدخول
        for session in sessions:
            all_activities.append({
                'type': 'تسجيل دخول',
                'description': f'من {session["location"] or "غير معروف"} - {session["device_info"] or "جهاز غير معروف"}',
                'amount': 0,
                'date': session['login_time'].strftime('%Y-%m-%d %H:%M:%S'),
                'category': 'أمان',
                'icon': '🔐'
            })
        
        # ترتيب جميع الأنشطة حسب التاريخ
        all_activities.sort(key=lambda x: x['date'], reverse=True)
        
        return jsonify({
            'success': True,
            'user': dict(user),
            'activities': all_activities[:100],  # أحدث 100 نشاط
            'stats': {
                'total_referrals': referral_stats['total_referrals'],
                'total_activities': len(all_activities)
            }
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب تفاصيل المستخدم: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': str(e)}), 500

@app.route('/api/customers/<int:customer_id>', methods=['DELETE'])
def delete_customer(customer_id):
    """حذف عميل"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # التحقق من وجود العميل
        cursor.execute('SELECT id FROM users WHERE id = %s', (customer_id,))
        if not cursor.fetchone():
            return jsonify({
                'success': False,
                'message': 'العميل غير موجود'
            }), 404
        
        # حذف العميل
        cursor.execute('DELETE FROM users WHERE id = %s', (customer_id,))
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم حذف العميل بنجاح'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'خطأ في حذف العميل: {str(e)}'
        }), 500

@app.route('/api/customers', methods=['POST'])
def add_customer():
    """إضافة عميل جديد"""
    try:
        data = request.get_json()
        
        # التحقق من البيانات المطلوبة
        required_fields = ['full_name', 'email', 'phone', 'birth_date', 'password']
        for field in required_fields:
            if not data.get(field):
                return jsonify({
                    'success': False,
                    'message': f'الحقل {field} مطلوب'
                }), 400
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # التحقق من عدم تكرار الإيميل أو الهاتف
        cursor.execute('SELECT id FROM users WHERE email = %s OR phone = %s', 
                      (data['email'], data['phone']))
        if cursor.fetchone():
            return jsonify({
                'success': False,
                'message': 'الإيميل أو رقم الهاتف مستخدم مسبقاً'
            }), 400
        
        # توليد رقم عضوية جديد
        member_id = generate_member_id()
        
        # تشفير كلمة المرور
        hashed_password = bcrypt.hashpw(data['password'].encode('utf-8'), bcrypt.gensalt())
        
        # إدراج العميل الجديد
        cursor.execute('''
            INSERT INTO users (member_id, full_name, email, phone, birth_date, password, points, is_verified)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ''', (member_id, data['full_name'], data['email'], data['phone'], 
              data['birth_date'], hashed_password.decode('utf-8'), 0, True))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم إضافة العميل بنجاح',
            'member_id': member_id
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'خطأ في إضافة العميل: {str(e)}'
        }), 500

@app.route('/api/customers/<int:customer_id>', methods=['PUT'])
def update_customer(customer_id):
    """تحديث بيانات عميل"""
    try:
        data = request.get_json()
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # التحقق من وجود العميل
        cursor.execute('SELECT id FROM users WHERE id = %s', (customer_id,))
        if not cursor.fetchone():
            return jsonify({
                'success': False,
                'message': 'العميل غير موجود'
            }), 404
        
        # بناء استعلام التحديث
        update_fields = []
        params = []
        
        if data.get('full_name'):
            update_fields.append('full_name = %s')
            params.append(data['full_name'])
        
        if data.get('email'):
            update_fields.append('email = %s')
            params.append(data['email'])
        
        if data.get('phone'):
            update_fields.append('phone = %s')
            params.append(data['phone'])
        
        if data.get('birth_date'):
            update_fields.append('birth_date = %s')
            params.append(data['birth_date'])
        
        if data.get('points') is not None:
            update_fields.append('points = %s')
            params.append(data['points'])
        
        if not update_fields:
            return jsonify({
                'success': False,
                'message': 'لا توجد بيانات للتحديث'
            }), 400
        
        params.append(customer_id)
        
        cursor.execute(f'''
            UPDATE users 
            SET {', '.join(update_fields)}
            WHERE id = %s
        ''', params)
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم تحديث بيانات العميل بنجاح'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'خطأ في تحديث العميل: {str(e)}'
        }), 500

# ==============================================
# �️ APIs إدارة المستخدمين المتقدمة (Admin Advanced)
# ==============================================

@app.route('/api/admin/delete-user/<int:user_id>', methods=['DELETE'])
def admin_delete_user(user_id):
    """حذف مستخدم نهائياً من النظام (Admin Only)"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'فشل الاتصال بقاعدة البيانات'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # التحقق من وجود المستخدم
        cursor.execute('SELECT id, full_name, email, member_id FROM users WHERE id = %s', (user_id,))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'message': 'المستخدم غير موجود'}), 404
        
        print(f"⚠️ بدء حذف المستخدم: {user['full_name']} ({user['email']}) - ID: {user_id}")
        
        # حذف جميع البيانات المرتبطة بالمستخدم
        try:
            # 1. حذف معاملات النقاط
            cursor.execute('DELETE FROM point_transactions WHERE user_email = %s', (user['email'],))
            print(f"   ✅ تم حذف {cursor.rowcount} معاملة نقاط")
            
            # 2. حذف التحويلات (كمرسل أو مستقبل)
            cursor.execute('DELETE FROM point_transfers WHERE sender_id = %s OR recipient_id = %s', 
                          (user_id, user_id))
            print(f"   ✅ تم حذف {cursor.rowcount} تحويل")
            
            # 3. حذف الإشعارات
            cursor.execute('DELETE FROM notifications WHERE user_id = %s', (user_id,))
            print(f"   ✅ تم حذف {cursor.rowcount} إشعار")
            
            # 4. حذف رموز التحقق
            cursor.execute('DELETE FROM verification_codes WHERE user_email = %s', (user['email'],))
            print(f"   ✅ تم حذف {cursor.rowcount} رمز تحقق")
            
            # 5. حذف QR codes
            cursor.execute('DELETE FROM qr_codes WHERE user_email = %s', (user['email'],))
            print(f"   ✅ تم حذف {cursor.rowcount} كود QR")
            
            # 6. حذف الجلسات
            cursor.execute('DELETE FROM sessions WHERE user_id = %s', (user_id,))
            print(f"   ✅ تم حذف {cursor.rowcount} جلسة")
            
            # 7. حذف بيانات المستخدم نفسه (أخيراً)
            cursor.execute('DELETE FROM users WHERE id = %s', (user_id,))
            print(f"   ✅ تم حذف المستخدم من جدول users")
            
            conn.commit()
            conn.close()
            
            print(f"🎉 تم حذف المستخدم {user['full_name']} بنجاح!")
            
            return jsonify({
                'success': True,
                'message': f'تم حذف المستخدم {user["full_name"]} وجميع بياناته نهائياً'
            })
            
        except Exception as e:
            conn.rollback()
            conn.close()
            print(f"❌ خطأ في حذف المستخدم: {str(e)}")
            return jsonify({'success': False, 'message': f'فشل في حذف المستخدم: {str(e)}'}), 500
        
    except Exception as e:
        print(f"❌ خطأ عام في حذف المستخدم: {str(e)}")
        return jsonify({'success': False, 'message': str(e)}), 500


@app.route('/api/admin/block-user/<int:user_id>', methods=['POST'])
def admin_block_user(user_id):
    """حظر مستخدم من النظام (Admin Only)"""
    try:
        data = request.get_json() or {}
        reason = data.get('reason', 'لم يتم تحديد سبب')
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'فشل الاتصال بقاعدة البيانات'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # التحقق من وجود المستخدم
        cursor.execute('SELECT id, full_name, email FROM users WHERE id = %s', (user_id,))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'message': 'المستخدم غير موجود'}), 404
        
        # إضافة عمود is_blocked إذا لم يكن موجوداً
        try:
            cursor.execute('''
                ALTER TABLE users 
                ADD COLUMN IF NOT EXISTS is_blocked BOOLEAN DEFAULT FALSE,
                ADD COLUMN IF NOT EXISTS block_reason TEXT,
                ADD COLUMN IF NOT EXISTS blocked_at TIMESTAMP
            ''')
        except:
            pass
        
        # حظر المستخدم
        cursor.execute('''
            UPDATE users 
            SET is_blocked = TRUE,
                block_reason = %s,
                blocked_at = NOW(),
                is_verified = FALSE
            WHERE id = %s
        ''', (reason, user_id))
        
        # حذف جميع جلساته النشطة
        cursor.execute('DELETE FROM sessions WHERE user_id = %s', (user_id,))
        
        conn.commit()
        conn.close()
        
        print(f"🔒 تم حظر المستخدم: {user['full_name']} - السبب: {reason}")
        
        return jsonify({
            'success': True,
            'message': f'تم حظر {user["full_name"]} بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في حظر المستخدم: {str(e)}")
        return jsonify({'success': False, 'message': str(e)}), 500


@app.route('/api/admin/unblock-user/<int:user_id>', methods=['POST'])
def admin_unblock_user(user_id):
    """إلغاء حظر مستخدم (Admin Only)"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'فشل الاتصال بقاعدة البيانات'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # التحقق من وجود المستخدم
        cursor.execute('SELECT id, full_name, email FROM users WHERE id = %s', (user_id,))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'message': 'المستخدم غير موجود'}), 404
        
        # إلغاء الحظر
        cursor.execute('''
            UPDATE users 
            SET is_blocked = FALSE,
                block_reason = NULL,
                blocked_at = NULL,
                is_verified = TRUE
            WHERE id = %s
        ''', (user_id,))
        
        conn.commit()
        conn.close()
        
        print(f"🔓 تم إلغاء حظر المستخدم: {user['full_name']}")
        
        return jsonify({
            'success': True,
            'message': f'تم إلغاء حظر {user["full_name"]} بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في إلغاء الحظر: {str(e)}")
        return jsonify({'success': False, 'message': str(e)}), 500

# ==============================================
# �💳 API المدفوعات للمتاجر (Payment API)
# ==============================================

@app.route('/api/start_payment', methods=['POST'])
@require_api_key
def start_payment():
    """بدء عملية الدفع بالنقاط - إرسال رمز التحقق"""
    try:
        data = request.get_json()
        
        # التحقق من البيانات المطلوبة
        email_or_member = data.get('email_or_member', '').strip()
        amount = data.get('amount', 0)
        
        if not email_or_member or not amount:
            return jsonify({
                'success': False,
                'message': 'الإيميل أو رقم العضوية والمبلغ مطلوبان'
            }), 400
        
        if amount <= 0:
            return jsonify({
                'success': False,
                'message': 'المبلغ يجب أن يكون أكبر من صفر'
            }), 400
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # البحث عن المستخدم
        if '@' in email_or_member:
            cursor.execute('SELECT id, email, full_name, points, is_verified FROM users WHERE email = %s', 
                          (email_or_member.lower(),))
        elif email_or_member.startswith('LA-ROJ'):
            cursor.execute('SELECT id, email, full_name, points, is_verified FROM users WHERE member_id = %s', 
                          (email_or_member,))
        else:
            cursor.execute('SELECT id, email, full_name, points, is_verified FROM users WHERE phone = %s', 
                          (email_or_member,))
        
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({
                'success': False,
                'message': 'المستخدم غير موجود'
            }), 404
        
        if not user['is_verified']:
            conn.close()
            return jsonify({
                'success': False,
                'message': 'حساب المستخدم غير مفعل'
            }), 403
        
        # التحقق من كفاية الرصيد
        if user['points'] < amount:
            conn.close()
            return jsonify({
                'success': False,
                'message': f'الرصيد غير كافي. الرصيد الحالي: {user["points"]} نقطة، المطلوب: {amount} نقطة'
            }), 400
        
        # توليد رمز التحقق للدفع
        verification_code = str(random.randint(100000, 999999))
        expires_at = datetime.now() + timedelta(minutes=5)
        
        # حذف رموز التحقق القديمة للمستخدم
        cursor.execute('''
            DELETE FROM payment_verifications 
            WHERE email = %s AND merchant_id = %s
        ''', (user['email'], request.merchant['id']))
        
        # إدراج رمز التحقق الجديد
        cursor.execute('''
            INSERT INTO payment_verifications (email, merchant_id, amount, verification_code, expires_at)
            VALUES (%s, %s, %s, %s, %s)
        ''', (user['email'], request.merchant['id'], amount, verification_code, expires_at))
        
        conn.commit()
        conn.close()
        
        # إرسال رمز التحقق عبر الإيميل
        print(f"🔄 محاولة إرسال رمز التحقق إلى: {user['email']}")
        print(f"🔢 رمز التحقق: {verification_code}")
        
        email_result = send_verification_code(
            user['email'], 
            verification_code, 
            'payment',
            {
                'merchant_name': request.merchant['name'],
                'amount': amount,
                'user_name': user['full_name']
            }
        )
        
        print(f"📧 نتيجة إرسال الإيميل: {email_result}")
        
        if email_result.get('success'):
            return jsonify({
                'success': True,
                'message': 'تم إرسال رمز التحقق إلى الإيميل',
                'user_name': user['full_name'],
                'current_points': user['points'],
                'amount': amount,
                'remaining_after_payment': user['points'] - amount
            })
        else:
            return jsonify({
                'success': False,
                'message': 'فشل في إرسال رمز التحقق'
            }), 500
            
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'حدث خطأ: {str(e)}'
        }), 500

@app.route('/api/verify_code', methods=['POST'])
@require_api_key
def verify_code():
    """التحقق من رمز التحقق وتنفيذ العملية"""
    try:
        data = request.get_json()
        
        email_or_member = data.get('email_or_member', '').strip()
        verification_code = data.get('verification_code', '').strip()
        
        if not email_or_member or not verification_code:
            return jsonify({
                'success': False,
                'message': 'جميع الحقول مطلوبة'
            }), 400
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # البحث عن المستخدم
        if '@' in email_or_member:
            cursor.execute('SELECT id, email, full_name, points, member_id FROM users WHERE email = %s', 
                          (email_or_member.lower(),))
        elif email_or_member.startswith('LA-ROJ'):
            cursor.execute('SELECT id, email, full_name, points, member_id FROM users WHERE member_id = %s', 
                          (email_or_member,))
        else:
            cursor.execute('SELECT id, email, full_name, points, member_id FROM users WHERE phone = %s', 
                          (email_or_member,))
        
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({
                'success': False,
                'message': 'المستخدم غير موجود'
            }), 404
        
        # التحقق من رمز التحقق
        cursor.execute('''
            SELECT id, amount FROM payment_verifications 
            WHERE email = %s AND merchant_id = %s AND verification_code = %s 
            AND expires_at > %s AND is_used = FALSE
        ''', (user['email'], request.merchant['id'], verification_code, datetime.now()))
        
        payment_verification = cursor.fetchone()
        
        if not payment_verification:
            conn.close()
            return jsonify({
                'success': False,
                'message': 'رمز التحقق غير صحيح أو منتهي الصلاحية'
            }), 400
        
        amount = payment_verification['amount']
        
        # التحقق من كفاية الرصيد مرة أخرى
        if user['points'] < amount:
            conn.close()
            return jsonify({
                'success': False,
                'message': 'الرصيد غير كافي'
            }), 400
        # تنفيذ العملية - خصم النقاط
        new_points = user['points'] - amount
        
        cursor.execute('UPDATE users SET points = %s WHERE id = %s', (new_points, user['id']))
        
        # تسجيل المعاملة
        cursor.execute('''
            INSERT INTO transactions (user_id, merchant_id, points, transaction_type, description, status)
            VALUES (%s, %s, %s, 'debit', %s, 'completed')
        ''', (user['id'], request.merchant['id'], -amount, 
              f'دفع في متجر {request.merchant["name"]}'))
        
        # تحديث حالة رمز التحقق
        cursor.execute('UPDATE payment_verifications SET is_used = TRUE WHERE id = %s', 
                      (payment_verification['id'],))
        
        conn.commit()
        conn.close()
        
        # إرسال إيميل تأكيد الدفع
        try:
            from email_service import send_verification_code
            send_verification_code(
                user['email'], 
                "", 
                "payment_success",
                user_name=user['full_name'],
                member_id=user['member_id'],
                amount_paid=amount,
                points_before=user['points'],
                points_after=new_points,
                merchant_name=request.merchant['name'],
                timestamp=datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            )
            print(f"✅ Email confirmation sent to {user['email']}")
        except Exception as e:
            print(f"⚠️ Failed to send confirmation email: {e}")
        
        return jsonify({
            'success': True,
            'message': 'تم تنفيذ الدفع بنجاح',
            'transaction_details': {
                'user_name': user['full_name'],
                'member_id': user['member_id'],
                'amount_paid': amount,
                'points_before': user['points'],
                'points_after': new_points,
                'merchant_name': request.merchant['name'],
                'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            }
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'حدث خطأ: {str(e)}'
        }), 500

@app.route('/api/add_points', methods=['POST'])
@require_api_key
def add_points():
    """إضافة نقاط للعميل (مكافآت الشراء)"""
    try:
        data = request.get_json()
        
        email_or_member = data.get('email_or_member', '').strip()
        points = data.get('points', 0)
        description = data.get('description', 'مكافأة شراء')
        
        if not email_or_member or points <= 0:
            return jsonify({
                'success': False,
                'message': 'المعلومات المطلوبة غير صحيحة'
            }), 400
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # البحث عن المستخدم
        if '@' in email_or_member:
            cursor.execute('SELECT id, email, full_name, points, member_id FROM users WHERE email = %s', 
                          (email_or_member.lower(),))
        elif email_or_member.startswith('LA-ROJ'):
            cursor.execute('SELECT id, email, full_name, points, member_id FROM users WHERE member_id = %s', 
                          (email_or_member,))
        else:
            cursor.execute('SELECT id, email, full_name, points, member_id FROM users WHERE phone = %s', 
                          (email_or_member,))
        
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({
                'success': False,
                'message': 'المستخدم غير موجود'
            }), 404
        
        # إضافة النقاط
        new_points = user['points'] + points
        cursor.execute('UPDATE users SET points = %s WHERE id = %s', (new_points, user['id']))
        
        # تسجيل المعاملة
        cursor.execute('''
            INSERT INTO transactions (user_id, merchant_id, points, transaction_type, description, status)
            VALUES (%s, %s, %s, 'credit', %s, 'completed')
        ''', (user['id'], request.merchant['id'], points, description))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم إضافة النقاط بنجاح',
            'transaction_details': {
                'user_name': user['full_name'],
                'member_id': user['member_id'],
                'points_added': points,
                'points_before': user['points'],
                'points_after': new_points,
                'merchant_name': request.merchant['name'],
                'description': description
            }
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'حدث خطأ: {str(e)}'
        }), 500

@app.route('/api/user_points', methods=['GET'])
@require_api_key
def get_user_points():
    """الحصول على رصيد نقاط العميل"""
    try:
        email_or_member = request.args.get('email_or_member', '').strip()
        
        if not email_or_member:
            return jsonify({
                'success': False,
                'message': 'الإيميل أو رقم العضوية مطلوب'
            }), 400
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # البحث عن المستخدم
        if '@' in email_or_member:
            cursor.execute('SELECT id, member_id, full_name, points, email FROM users WHERE email = %s', 
                          (email_or_member.lower(),))
        elif email_or_member.startswith('LA-ROJ'):
            cursor.execute('SELECT id, member_id, full_name, points, email FROM users WHERE member_id = %s', 
                          (email_or_member,))
        else:
            cursor.execute('SELECT id, member_id, full_name, points, email FROM users WHERE phone = %s', 
                          (email_or_member,))
        
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({
                'success': False,
                'message': 'المستخدم غير موجود'
            }), 404
        
        conn.close()
        
        return jsonify({
            'success': True,
            'user_details': {
                'member_id': user['member_id'],
                'full_name': user['full_name'],
                'email': user['email'],
                'points': user['points']
            }
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'حدث خطأ: {str(e)}'
        }), 500

# ==============================================
# 🏪 إدارة المتاجر (Merchants Management)
# ==============================================

@app.route('/admin/merchants')
def merchants_admin():
    """صفحة إدارة المتاجر"""
    return render_template('merchants.html')

@app.route('/api/merchants', methods=['GET'])
def get_merchants():
    """جلب جميع المتاجر"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT id, name, email, api_key, is_active, created_at
            FROM merchants 
            ORDER BY created_at DESC
        ''')
        
        merchants = cursor.fetchall()
        
        merchants_list = []
        for merchant in merchants:
            merchants_list.append({
                'id': merchant['id'],
                'name': merchant['name'],
                'email': merchant['email'],
                'api_key': merchant['api_key'],
                'is_active': merchant['is_active'],
                'created_at': merchant['created_at'].strftime('%Y-%m-%d %H:%M:%S') if merchant['created_at'] else ''
            })
        
        conn.close()
        return jsonify({
            'success': True,
            'merchants': merchants_list,
            'total': len(merchants_list)
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'خطأ في جلب البيانات: {str(e)}'
        }), 500

@app.route('/api/merchants', methods=['POST'])
def add_merchant():
    """إضافة متجر جديد"""
    try:
        data = request.get_json()
        
        name = data.get('name', '').strip()
        email = data.get('email', '').strip()
        
        if not name:
            return jsonify({
                'success': False,
                'message': 'اسم المتجر مطلوب'
            }), 400
        
        # توليد API Key فريد
        api_key = secrets.token_urlsafe(32)
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # التحقق من عدم تكرار الاسم
        cursor.execute('SELECT id FROM merchants WHERE name = %s', (name,))
        if cursor.fetchone():
            return jsonify({
                'success': False,
                'message': 'اسم المتجر مستخدم مسبقاً'
            }), 400
        
        # إدراج المتجر الجديد
        cursor.execute('''
            INSERT INTO merchants (name, email, api_key)
            VALUES (%s, %s, %s)
        ''', (name, email, api_key))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم إضافة المتجر بنجاح',
            'api_key': api_key
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'خطأ في إضافة المتجر: {str(e)}'
        }), 500

@app.route('/api/merchants/<int:merchant_id>', methods=['PUT'])
def update_merchant(merchant_id):
    """تحديث بيانات متجر"""
    try:
        data = request.get_json()
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # التحقق من وجود المتجر
        cursor.execute('SELECT id FROM merchants WHERE id = %s', (merchant_id,))
        if not cursor.fetchone():
            return jsonify({
                'success': False,
                'message': 'المتجر غير موجود'
            }), 404
        
        # بناء استعلام التحديث
        update_fields = []
        params = []
        
        if data.get('name'):
            update_fields.append('name = %s')
            params.append(data['name'])
        
        if data.get('email'):
            update_fields.append('email = %s')
            params.append(data['email'])
        
        if 'is_active' in data:
            update_fields.append('is_active = %s')
            params.append(data['is_active'])
        
        if not update_fields:
            return jsonify({
                'success': False,
                'message': 'لا توجد بيانات للتحديث'
            }), 400
        
        params.append(merchant_id)
        
        cursor.execute(f'''
            UPDATE merchants 
            SET {', '.join(update_fields)}
            WHERE id = %s
        ''', params)
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم تحديث بيانات المتجر بنجاح'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'خطأ في تحديث المتجر: {str(e)}'
        }), 500

@app.route('/api/merchants/<int:merchant_id>/regenerate-key', methods=['POST'])
def regenerate_api_key(merchant_id):
    """إعادة توليد API Key للمتجر"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # التحقق من وجود المتجر
        cursor.execute('SELECT id FROM merchants WHERE id = %s', (merchant_id,))
        if not cursor.fetchone():
            return jsonify({
                'success': False,
                'message': 'المتجر غير موجود'
            }), 404
        
        # توليد مفتاح جديد
        new_api_key = secrets.token_urlsafe(32)
        
        cursor.execute('UPDATE merchants SET api_key = %s WHERE id = %s', (new_api_key, merchant_id))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم إعادة توليد المفتاح بنجاح',
            'new_api_key': new_api_key
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'خطأ في إعادة توليد المفتاح: {str(e)}'
        }), 500

# ==============================================
# 🧾 صفحة الدفع للعملاء (Payment Page)
# ==============================================

@app.route('/payment')
def payment_page():
    """صفحة الدفع بالنقاط"""
    return render_template('payment.html')

@app.route('/create_test_merchant')
def create_test_merchant():
    """إنشاء متجر اختبار سريع"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # إنشاء API Key جديد
        import secrets
        new_api_key = secrets.token_urlsafe(32)
        
        # إدراج متجر اختبار
        cursor.execute('''
            INSERT INTO merchants (name, email, api_key, is_active)
            VALUES (%s, %s, %s, %s)
        ''', ('متجر روجر الاختبار', 'test@rogerburger.com', new_api_key, True))
        
        merchant_id = cursor.lastrowid
        conn.commit()
        cursor.close()
        conn.close()
        
        return f"""
        <!DOCTYPE html>
        <html dir="rtl" lang="ar">
        <head>
            <meta charset="UTF-8">
            <meta name="viewport" content="width=device-width, initial-scale=1.0">
            <title>متجر اختبار جديد</title>
            <style>
                body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; margin: 40px; background: #f5f5f5; }}
                .container {{ max-width: 700px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }}
                .success {{ color: #28a745; background: #d4edda; padding: 20px; border-radius: 5px; margin: 20px 0; }}
                .api-key {{ font-family: monospace; background: #fff3cd; padding: 10px; border-radius: 5px; word-break: break-all; margin: 15px 0; border: 2px solid #ffc107; }}
                .btn {{ background: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; margin: 10px 5px; display: inline-block; }}
                .copy-btn {{ background: #28a745; }}
            </style>
        </head>
        <body>
            <div class="container">
                <h1>🎉 تم إنشاء متجر اختبار جديد!</h1>
                
                <div class="success">
                    <h3>✅ بيانات المتجر:</h3>
                    <strong>🆔 المعرف:</strong> {merchant_id}<br>
                    <strong>🏪 اسم المتجر:</strong> متجر روجر الاختبار<br>
                    <strong>📧 الإيميل:</strong> test@rogerburger.com<br>
                    <strong>📊 الحالة:</strong> نشط ✅
                </div>
                
                <h3>🔑 API Key الجديد:</h3>
                <div class="api-key" id="apiKey">{new_api_key}</div>
                
                <div style="text-align: center; margin-top: 30px;">
                    <button class="btn copy-btn" onclick="copyApiKey()">📋 نسخ API Key</button>
                    <a href="/check_api_key/{new_api_key}" class="btn">🔍 فحص API Key</a>
                    <a href="/payment.html" class="btn">💳 اختبار الدفع</a>
                    <a href="/merchants" class="btn">🏪 إدارة المتاجر</a>
                </div>
                
                <div style="margin-top: 30px; padding: 15px; background: #e3f2fd; border-radius: 5px;">
                    <h4>📝 كيفية الاستخدام:</h4>
                    1. انسخ API Key أعلاه<br>
                    2. اذهب لصفحة الدفع<br>
                    3. استخدم هذا API Key في الاختبار<br>
                    4. يمكنك استخدام أي رقم هاتف وأي مبلغ للاختبار
                </div>
            </div>
            
            <script>
                function copyApiKey() {{
                    const apiKey = document.getElementById('apiKey').textContent;
                    navigator.clipboard.writeText(apiKey).then(function() {{
                        alert('تم نسخ API Key! ✅');
                    }}, function() {{
                        // Fallback for older browsers
                        const textArea = document.createElement("textarea");
                        textArea.value = apiKey;
                        document.body.appendChild(textArea);
                        textArea.select();
                        document.execCommand('copy');
                        document.body.removeChild(textArea);
                        alert('تم نسخ API Key! ✅');
                    }});
                }}
            </script>
        </body>
        </html>
        """
        
    except Exception as e:
        return f"""
        <html dir="rtl">
        <body style="font-family: Arial; margin: 40px; background: #f8f9fa;">
            <div style="max-width: 600px; margin: 0 auto; background: white; padding: 30px; border-radius: 10px;">
                <h1 style="color: #dc3545;">❌ خطأ في إنشاء المتجر</h1>
                <div style="background: #f8d7da; padding: 15px; border-radius: 5px; color: #721c24;">
                    <strong>تفاصيل الخطأ:</strong><br>
                    {str(e)}
                </div>
            </div>
        </body>
        </html>
        """, 500

@app.route('/api/verify_code_only', methods=['POST'])
@require_api_key
def verify_code_only():
    """التحقق من رمز التحقق فقط بدون إجراء الدفع"""
    try:
        data = request.get_json()
        phone_or_email = data.get('phone_or_email', '').strip()
        verification_code = data.get('verification_code', '').strip()

        if not phone_or_email or not verification_code:
            return jsonify({'success': False, 'message': 'يرجى إدخال جميع البيانات المطلوبة'}), 400

        # استخدام وظيفة التحقق الجديدة من email_service
        from email_service import verify_code
        verification_result = verify_code(phone_or_email, verification_code, "payment")
        
        if not verification_result["valid"]:
            return jsonify({'success': False, 'message': verification_result["message"]}), 400

        # الحصول على بيانات المستخدم بعد التحقق الناجح
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute('''
            SELECT id, email, phone, member_id, points, full_name 
            FROM users 
            WHERE email = %s OR phone = %s OR member_id = %s
        ''', (phone_or_email, phone_or_email, phone_or_email))

        user = cursor.fetchone()
        cursor.close()
        conn.close()
        
        if not user:
            return jsonify({'success': False, 'message': 'لم يتم العثور على المستخدم'}), 400

        return jsonify({
            'success': True,
            'message': 'تم التحقق من الرمز بنجاح! ✅',
            'user': {
                'id': user['id'],
                'email': user['email'],
                'phone': user['phone'],
                'member_id': user['member_id'],
                'full_name': user['full_name'] or 'عضو روجر',
                'points': user['points']
            }
        })

    except Exception as e:
        print(f"خطأ في verify_code_only: {e}")
        return jsonify({'success': False, 'message': 'حدث خطأ في النظام'}), 500

if __name__ == '__main__':
    print("🚀 بداية تشغيل الخادم...")
    
    # تهيئة قاعدة البيانات عند بدء التشغيل
    init_db()
    
    port = int(os.environ.get('PORT', 8080))
    print(f"🌐 الخادم يعمل على المنفذ: {port}")
    app.run(host='0.0.0.0', port=port, debug=True)

@app.route('/fix-database-schema')
def fix_database_schema():
    """إصلاح شامل لمخطط قاعدة البيانات"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # قائمة بجميع الأعمدة المطلوبة مع القيم الافتراضية
        columns_to_add = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS points INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS points_balance INTEGER DEFAULT 0", 
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS total_points INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS loyalty_tier VARCHAR(20) DEFAULT 'نحاسي'",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS tier VARCHAR(20) DEFAULT 'نحاسي'",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS tier_benefits TEXT DEFAULT ''",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS referral_code VARCHAR(10)",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS referred_by VARCHAR(255)",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS total_spent DECIMAL(10,2) DEFAULT 0.00",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS status VARCHAR(20) DEFAULT 'نشط'"
        ]
        
        results = []
        
        for sql in columns_to_add:
            try:
                cursor.execute(sql)
                results.append(f"✅ {sql}")
            except Exception as e:
                results.append(f"⚠️ {sql} - {str(e)}")
        
        # إنشاء جداول نظام المحفظة
        wallet_tables = [
            """CREATE TABLE IF NOT EXISTS point_transactions (
                id SERIAL PRIMARY KEY,
                user_email VARCHAR(255) NOT NULL,
                points INTEGER NOT NULL,
                transaction_type VARCHAR(50) NOT NULL,
                reason VARCHAR(255) NOT NULL,
                reference_id VARCHAR(100),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP,
                status VARCHAR(20) DEFAULT 'active'
            )""",
            
            """CREATE TABLE IF NOT EXISTS loyalty_tiers (
                id SERIAL PRIMARY KEY,
                tier_name VARCHAR(50) UNIQUE NOT NULL,
                min_spent DECIMAL(10,2) NOT NULL,
                points_multiplier DECIMAL(3,2) DEFAULT 1.00,
                benefits TEXT,
                color VARCHAR(7) DEFAULT '#cd7f32',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )""",
            
            """CREATE TABLE IF NOT EXISTS rewards (
                id SERIAL PRIMARY KEY,
                title VARCHAR(255) NOT NULL,
                description TEXT,
                points_required INTEGER NOT NULL,
                reward_type VARCHAR(50) NOT NULL,
                value DECIMAL(10,2),
                image_url TEXT,
                is_active BOOLEAN DEFAULT true,
                usage_limit INTEGER DEFAULT -1,
                used_count INTEGER DEFAULT 0,
                expiry_date TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )"""
        ]
        
        for sql in wallet_tables:
            try:
                cursor.execute(sql)
                results.append("✅ تم إنشاء/تحديث الجدول")
            except Exception as e:
                results.append(f"⚠️ خطأ في الجدول: {str(e)}")
        
        # إدراج البيانات الأساسية
        try:
            cursor.execute("INSERT INTO loyalty_tiers (tier_name, min_spent, points_multiplier, benefits, color) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tier_name) DO NOTHING", 
                         ('نحاسي', 0, 1.0, 'نقاط عادية - خصم 5%', '#cd7f32'))
            cursor.execute("INSERT INTO loyalty_tiers (tier_name, min_spent, points_multiplier, benefits, color) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tier_name) DO NOTHING", 
                         ('فضي', 1000, 1.2, 'نقاط مضاعفة 1.2x - خصم 10%', '#c0c0c0'))
            cursor.execute("INSERT INTO loyalty_tiers (tier_name, min_spent, points_multiplier, benefits, color) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tier_name) DO NOTHING", 
                         ('ذهبي', 5000, 1.5, 'نقاط مضاعفة 1.5x - خصم 15%', '#ffd700'))
            cursor.execute("INSERT INTO loyalty_tiers (tier_name, min_spent, points_multiplier, benefits, color) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tier_name) DO NOTHING", 
                         ('ماسي', 15000, 2.0, 'نقاط مضاعفة 2x - خصم 25%', '#b9f2ff'))
            results.append("✅ تم إدراج مستويات الولاء")
        except Exception as e:
            results.append(f"⚠️ خطأ في مستويات الولاء: {str(e)}")
        
        # تحديث المستخدمين الموجودين
        try:
            cursor.execute("UPDATE users SET loyalty_tier = 'نحاسي' WHERE loyalty_tier IS NULL OR loyalty_tier = ''")
            cursor.execute("UPDATE users SET points = 0 WHERE points IS NULL")
            cursor.execute("UPDATE users SET total_spent = 0 WHERE total_spent IS NULL")
            results.append("✅ تم تحديث بيانات المستخدمين الموجودين")
        except Exception as e:
            results.append(f"⚠️ خطأ في تحديث المستخدمين: {str(e)}")
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True, 
            'message': 'تم إصلاح مخطط قاعدة البيانات بنجاح',
            'details': results
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/migrate-existing-users')
def migrate_existing_users():
    """تحويل المستخدمين الموجودين لنظام المحفظة"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # الحصول على جميع المستخدمين المفعلين
        cursor.execute("SELECT id, email, full_name FROM users WHERE is_verified = true")
        users = cursor.fetchall()
        
        updated_count = 0
        for user in users:
            user_id, email, full_name = user[0], user[1], user[2]
            
            # تحديث بيانات المحفظة إذا كانت فارغة
            cursor.execute("""
                UPDATE users SET 
                    points = COALESCE(points, 0),
                    loyalty_tier = COALESCE(loyalty_tier, 'نحاسي'),
                    total_spent = COALESCE(total_spent, 0.00),
                    referral_code = COALESCE(referral_code, %s)
                WHERE id = %s
            """, (f"REF{user_id:06d}", user_id))
            
            # إضافة نقاط ترحيبية إذا لم تكن موجودة
            cursor.execute("""
                INSERT INTO point_transactions (user_email, points, transaction_type, reason, created_at)
                SELECT %s, 50, 'earn', 'نقاط ترحيبية', CURRENT_TIMESTAMP
                WHERE NOT EXISTS (
                    SELECT 1 FROM point_transactions WHERE user_email = %s AND reason = 'نقاط ترحيبية'
                )
            """, (email, email))
            
            updated_count += 1
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True, 
            'message': f'تم تحديث {updated_count} مستخدم لنظام المحفظة',
            'updated_users': updated_count
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/create-test-user')
def create_test_user():
    """إنشاء مستخدم تجريبي للاختبار"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # تحقق من وجود المستخدم التجريبي
        cursor.execute("SELECT id FROM users WHERE email = %s", ('test@roger.com',))
        existing_user = cursor.fetchone()
        
        if existing_user:
            return jsonify({'success': True, 'message': 'المستخدم التجريبي موجود مسبقاً'})
        
        # إنشاء مستخدم تجريبي
        member_id = generate_member_id()
        hashed_password = bcrypt.hashpw('123456'.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        
        cursor.execute('''
            INSERT INTO users (member_id, full_name, email, phone, birth_date, password, is_verified, points, loyalty_tier, referral_code, total_spent)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (member_id, 'مستخدم تجريبي', 'test@roger.com', '0500000000', '1990-01-01', hashed_password, True, 100, 'نحاسي', 'TEST123', 0.0))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True, 
            'message': 'تم إنشاء المستخدم التجريبي بنجاح',
            'user': {
                'email': 'test@roger.com',
                'password': '123456',
                'member_id': member_id,
                'points': 100
            }
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

# =================================
# 🎯 Roger Burger Wallet API Routes
# =================================

@app.route('/api/wallet/<email>', methods=['GET'])
def get_wallet_simple(email):
    """الحصول على معلومات المحفظة - مسار مبسط"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        wallet = RogerWalletNew(conn)
        result = wallet.get_user_wallet(email)
        
        # إذا لم يتم العثور على المستخدم، تحقق إذا كان موجود في الجدول ولكن بدون محفظة
        if not result['success'] and 'غير موجود' in result['error']:
            # محاولة إعداد المحفظة إذا كان المستخدم موجود
            setup_result = wallet.setup_new_user_wallet(email)
            if setup_result['success']:
                print(f"✅ تم إعداد محفظة جديدة للمستخدم: {email}")
                result = wallet.get_user_wallet(email)
            else:
                print(f"❌ فشل في إعداد المحفظة للمستخدم: {email}")
        
        conn.close()
        return jsonify(result)
        
    except Exception as e:
        print(f"❌ خطأ في API المحفظة: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/wallet/info/<email>', methods=['GET'])
def get_wallet_info(email):
    """الحصول على معلومات المحفظة"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        wallet = RogerWalletNew(conn)
        result = wallet.get_user_wallet(email)
        
        conn.close()
        return jsonify(result)
        
    except Exception as e:
        print(f"❌ خطأ في API المحفظة: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/wallet/rewards/<int:user_points>', methods=['GET'])
def get_available_rewards(user_points):
    """الحصول على المكافآت المتاحة"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        wallet = RogerWalletNew(conn)
        result = wallet.get_available_rewards(user_points)
        
        conn.close()
        return jsonify(result)
        
    except Exception as e:
        print(f"❌ خطأ في جلب المكافآت: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/wallet/redeem', methods=['POST'])
def redeem_reward():
    """استبدال مكافأة"""
    try:
        data = request.get_json()
        email = data.get('email')
        reward_id = data.get('reward_id')
        
        if not email or not reward_id:
            return jsonify({'success': False, 'error': 'بيانات مفقودة'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        wallet = RogerWalletNew(conn)
        result = wallet.redeem_reward(email, reward_id)
        
        conn.close()
        return jsonify(result)
        
    except Exception as e:
        print(f"❌ خطأ في استبدال المكافأة: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/wallet/purchase', methods=['POST'])
def process_purchase():
    """معالجة عملية شراء"""
    try:
        data = request.get_json()
        email = data.get('email')
        amount = data.get('amount')
        items = data.get('items', [])
        
        if not email or not amount:
            return jsonify({'success': False, 'error': 'بيانات مفقودة'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        wallet = RogerWalletNew(conn)
        
        # معالجة الشراء
        purchase_result = wallet.process_purchase(email, float(amount), items)
        
        # التحقق من إكمال الإحالة إذا كان أول شراء
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM point_transactions WHERE user_email = %s AND transaction_type = 'earn'", (email,))
        purchase_count = cursor.fetchone()[0]
        
        if purchase_count == 1:  # أول شراء
            referral_result = wallet.complete_referral(email, float(amount))
            if referral_result['success']:
                purchase_result['referral_bonus'] = referral_result
        
        conn.close()
        return jsonify(purchase_result)
        
    except Exception as e:
        print(f"❌ خطأ في معالجة الشراء: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/wallet/referral', methods=['POST'])
def process_referral():
    """معالجة نظام الإحالة"""
    try:
        data = request.get_json()
        referrer_email = data.get('referrer_email')
        referred_email = data.get('referred_email')
        referral_code = data.get('referral_code')
        
        if not all([referrer_email, referred_email, referral_code]):
            return jsonify({'success': False, 'error': 'بيانات مفقودة'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        wallet = RogerWalletNew(conn)
        result = wallet.process_referral(referrer_email, referred_email, referral_code)
        
        conn.close()
        return jsonify(result)
        
    except Exception as e:
        print(f"❌ خطأ في معالجة الإحالة: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/wallet/setup-new-user', methods=['POST'])
def setup_new_user_wallet():
    """إعداد محفظة مستخدم جديد"""
    try:
        data = request.get_json()
        email = data.get('email')
        name = data.get('name')
        
        if not email or not name:
            return jsonify({'success': False, 'error': 'بيانات مفقودة'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        wallet = RogerWalletNew(conn)
        result = wallet.setup_new_user(email, name)
        
        conn.close()
        return jsonify(result)
        
    except Exception as e:
        print(f"❌ خطأ في إعداد المستخدم الجديد: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/wallet/add-points', methods=['POST'])
def add_points_manual():
    """إضافة نقاط يدوياً (للإداريين)"""
    try:
        data = request.get_json()
        email = data.get('email')
        points = data.get('points')
        reason = data.get('reason', 'إضافة يدوية من الإدارة')
        
        if not email or not points:
            return jsonify({'success': False, 'error': 'بيانات مفقودة'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        wallet = RogerWalletNew(conn)
        result = wallet.add_points(email, int(points), reason, "manual")
        
        conn.close()
        return jsonify(result)
        
    except Exception as e:
        print(f"❌ خطأ في إضافة النقاط: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/wallet/stats', methods=['GET'])
def get_loyalty_stats():
    """إحصائيات نظام الولاء"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        wallet = RogerWalletNew(conn)
        result = wallet.get_loyalty_statistics()
        
        conn.close()
        return jsonify(result)
        
    except Exception as e:
        print(f"❌ خطأ في جلب الإحصائيات: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/wallet/expire-points', methods=['POST'])
def expire_points_manual():
    """انتهاء صلاحية النقاط (تشغيل يدوي)"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        wallet = RogerWalletNew(conn)
        result = wallet.expire_points()
        
        conn.close()
        return jsonify(result)
        
    except Exception as e:
        print(f"❌ خطأ في انتهاء صلاحية النقاط: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/setup-wallet-database', methods=['POST'])
def setup_wallet_database():
    """إعداد قاعدة البيانات للمحفظة"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        print("🔧 تطبيق تحديثات المحفظة...")
        
        # إضافة أعمدة جديدة لجدول المستخدمين بشكل آمن
        updates = [
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS points INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS loyalty_tier VARCHAR(20) DEFAULT 'برونزي'", 
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS referral_code VARCHAR(10)",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS referred_by VARCHAR(255)",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS total_spent DECIMAL(10,2) DEFAULT 0.00",
        ]
        
        for update in updates:
            try:
                cursor.execute(update)
                print(f"  ✅ {update}")
            except Exception as e:
                print(f"  ⚠️ {update} - {e}")
        
        # إنشاء الجداول الأساسية
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS point_transactions (
                    id SERIAL PRIMARY KEY,
                    user_email VARCHAR(255) NOT NULL,
                    points INTEGER NOT NULL,
                    transaction_type VARCHAR(50) NOT NULL,
                    reason VARCHAR(255) NOT NULL,
                    reference_id VARCHAR(100),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMP,
                    status VARCHAR(20) DEFAULT 'active'
                )
            """)
            print("  ✅ إنشاء جدول point_transactions")
        except Exception as e:
            print(f"  ⚠️ جدول point_transactions - {e}")
        
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS loyalty_tiers (
                    id SERIAL PRIMARY KEY,
                    tier_name VARCHAR(50) NOT NULL,
                    min_spent DECIMAL(10,2) NOT NULL,
                    points_multiplier DECIMAL(3,2) DEFAULT 1.00,
                    benefits TEXT,
                    color VARCHAR(7) DEFAULT '#666666'
                )
            """)
            print("  ✅ إنشاء جدول loyalty_tiers")
        except Exception as e:
            print(f"  ⚠️ جدول loyalty_tiers - {e}")
        
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS rewards (
                    id SERIAL PRIMARY KEY,
                    title VARCHAR(255) NOT NULL,
                    description TEXT,
                    points_required INTEGER NOT NULL,
                    reward_type VARCHAR(50) NOT NULL,
                    value DECIMAL(10,2),
                    image_url VARCHAR(500),
                    is_active BOOLEAN DEFAULT true,
                    expiry_date TIMESTAMP,
                    usage_limit INTEGER DEFAULT -1,
                    used_count INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            print("  ✅ إنشاء جدول rewards")
        except Exception as e:
            print(f"  ⚠️ جدول rewards - {e}")
        
        # إدراج البيانات الأساسية
        try:
            cursor.execute("SELECT COUNT(*) FROM loyalty_tiers")
            if cursor.fetchone()[0] == 0:
                cursor.execute("""
                    INSERT INTO loyalty_tiers (tier_name, min_spent, points_multiplier, benefits, color) VALUES
                    ('برونزي', 0.00, 1.00, 'نقاط عادية - خصم 5%', '#cd7f32'),
                    ('فضي', 500.00, 1.25, 'نقاط مضاعفة 1.25x - خصم 10%', '#c0c0c0'),
                    ('ذهبي', 1500.00, 1.50, 'نقاط مضاعفة 1.5x - خصم 15%', '#ffd700'),
                    ('بلاتينيوم', 3000.00, 2.00, 'نقاط مضاعفة 2x - خصم 20%', '#e5e4e2')
                """)
                print("  ✅ إدراج مستويات الولاء")
        except Exception as e:
            print(f"  ⚠️ مستويات الولاء - {e}")
        
        try:
            cursor.execute("SELECT COUNT(*) FROM rewards")
            if cursor.fetchone()[0] == 0:
                cursor.execute("""
                    INSERT INTO rewards (title, description, points_required, reward_type, value) VALUES
                    ('خصم 10 ريال', 'خصم فوري 10 ريال على طلبك القادم', 100, 'discount', 10.00),
                    ('خصم 25 ريال', 'خصم فوري 25 ريال على طلبك القادم', 250, 'discount', 25.00),
                    ('خصم 50 ريال', 'خصم فوري 50 ريال على طلبك القادم', 500, 'discount', 50.00),
                    ('وجبة مجانية', 'احصل على برجر روجر الكلاسيكي مجاناً', 300, 'gift', 35.00),
                    ('قسيمة 100 ريال', 'قسيمة شراء بقيمة 100 ريال', 1000, 'voucher', 100.00)
                """)
                print("  ✅ إدراج المكافآت")
        except Exception as e:
            print(f"  ⚠️ المكافآت - {e}")
        
        # توليد أكواد إحالة للمستخدمين الموجودين
        try:
            cursor.execute("SELECT email FROM users WHERE referral_code IS NULL OR referral_code = ''")
            users_without_codes = cursor.fetchall()
            
            for user in users_without_codes:
                email = user[0]
                # توليد كود إحالة بسيط
                import random, string
                base = email.split('@')[0][:4].upper()
                random_part = ''.join(random.choices(string.digits, k=4))
                referral_code = f"RB{base}{random_part}"
                
                cursor.execute("UPDATE users SET referral_code = %s WHERE email = %s", (referral_code, email))
            
            print(f"  ✅ توليد أكواد إحالة لـ {len(users_without_codes)} مستخدم")
        except Exception as e:
            print(f"  ⚠️ أكواد الإحالة - {e}")
        
        # إضافة نقاط ترحيبية للمستخدمين الجدد
        try:
            cursor.execute("UPDATE users SET points = 50 WHERE points = 0 OR points IS NULL")
            print("  ✅ إضافة نقاط ترحيبية")
        except Exception as e:
            print(f"  ⚠️ النقاط الترحيبية - {e}")
        
        conn.commit()
        conn.close()
        
        return jsonify({'success': True, 'message': 'تم إعداد قاعدة البيانات بنجاح'})
        
    except Exception as e:
        print(f"❌ خطأ في إعداد قاعدة البيانات: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/check-database', methods=['GET'])
def check_database_status():
    """فحص حالة قاعدة البيانات"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # فحص الجداول الموجودة
        cursor.execute("""
            SELECT table_name FROM information_schema.tables 
            WHERE table_schema = 'public' 
            ORDER BY table_name
        """)
        
        tables = [row[0] for row in cursor.fetchall()]
        
        # فحص أعمدة جدول users
        cursor.execute("""
            SELECT column_name, data_type 
            FROM information_schema.columns 
            WHERE table_name = 'users' 
            ORDER BY ordinal_position
        """)
        
        user_columns = [{'name': row[0], 'type': row[1]} for row in cursor.fetchall()]
        
        conn.close()
        
        return jsonify({
            'success': True,
            'tables': tables,
            'user_columns': user_columns
        })
        
    except Exception as e:
        print(f"❌ خطأ في فحص قاعدة البيانات: {e}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/qr-code/<email>')
def get_dynamic_qr_code(email):
    """توليد QR Code ديناميكي جديد للمستخدم"""
    try:
        print(f"🔍 طلب QR Code جديد للمستخدم: {email}")
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # جلب بيانات المستخدم
        cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
        user = cursor.fetchone()
        
        if not user:
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'})
        
        # توليد QR Code data فريد
        current_timestamp = int(datetime.now().timestamp())
        session_id = secrets.token_hex(8)
        
        # إنشاء dynamic barcode number
        dynamic_barcode = f"BC{random.randint(100000000, 999999999)}"
        
        # إنشاء security hash
        security_data = f"{user['member_id']}{current_timestamp}{session_id}"
        security_hash = hashlib.sha256(security_data.encode()).hexdigest()[:16]
        
        # بناء QR Code data
        qr_data = {
            'member_id': user['member_id'],
            'barcode': dynamic_barcode,
            'timestamp': current_timestamp,
            'session': session_id,
            'points': user['points'],
            'security_hash': security_hash,
            'valid_until': current_timestamp + 59,  # صالح لمدة 59 ثانية
            'type': 'loyalty_card'
        }
        
        # محاولة حفظ QR Code في قاعدة البيانات (مع التعامل مع الأخطاء)
        try:
            # التحقق من وجود جدول qr_codes أولاً
            cursor.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables 
                    WHERE table_name = 'qr_codes'
                )
            """)
            table_exists = cursor.fetchone()['exists']
            
            if not table_exists:
                print("⚠️ جدول qr_codes غير موجود - إنشاء الجدول...")
                # إنشاء الجدول
                cursor.execute("""
                    CREATE TABLE qr_codes (
                        id SERIAL PRIMARY KEY,
                        member_id VARCHAR(50) NOT NULL,
                        barcode VARCHAR(20) NOT NULL UNIQUE,
                        qr_data TEXT NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        expires_at TIMESTAMP NOT NULL,
                        is_active BOOLEAN DEFAULT TRUE,
                        used_at TIMESTAMP NULL,
                        created_by VARCHAR(100) DEFAULT 'system'
                    )
                """)
                
                # إنشاء فهارس
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_qr_codes_member_id ON qr_codes(member_id)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_qr_codes_barcode ON qr_codes(barcode)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_qr_codes_expires_at ON qr_codes(expires_at)")
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_qr_codes_active ON qr_codes(is_active)")
                
                print("✅ تم إنشاء جدول qr_codes")
            
            # حفظ QR Code
            cursor.execute("""
                INSERT INTO qr_codes (member_id, barcode, qr_data, created_at, expires_at, is_active)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (barcode) DO UPDATE SET
                    qr_data = EXCLUDED.qr_data,
                    created_at = EXCLUDED.created_at,
                    expires_at = EXCLUDED.expires_at,
                    is_active = EXCLUDED.is_active
            """, (
                user['member_id'],
                dynamic_barcode,
                str(qr_data),
                datetime.now(),
                datetime.now() + timedelta(seconds=59),
                True
            ))
            
        except Exception as db_error:
            print(f"⚠️ تحذير - فشل في حفظ QR Code في قاعدة البيانات: {str(db_error)}")
            # لكن سنستمر لأن QR Code يعمل بدون حفظ
        
        conn.commit()
        cursor.close()
        conn.close()
        
        print(f"✅ تم توليد QR Code جديد: {dynamic_barcode}")
        
        return jsonify({
            'success': True,
            'qr_data': qr_data,
            'barcode': dynamic_barcode,
            'expires_in': 59,
            'timestamp': current_timestamp
        })
        
    except Exception as e:
        print(f"❌ خطأ في توليد QR Code: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/verify-qr-code', methods=['POST'])
def verify_qr_code():
    """التحقق من صحة QR Code للكاشير"""
    try:
        data = request.get_json()
        barcode = data.get('barcode')
        
        if not barcode:
            return jsonify({'success': False, 'error': 'رقم الباركود مطلوب'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # البحث عن QR Code والتحقق من صحته
        cursor.execute("""
            SELECT qr.*, u.name, u.email, u.points 
            FROM qr_codes qr
            JOIN users u ON qr.member_id = u.member_id
            WHERE qr.barcode = %s AND qr.is_active = true AND qr.expires_at > %s
        """, (barcode, datetime.now()))
        
        qr_record = cursor.fetchone()
        
        if not qr_record:
            return jsonify({'success': False, 'error': 'QR Code غير صالح أو منتهي الصلاحية'})
        
        # تعطيل QR Code بعد الاستخدام (اختياري)
        cursor.execute("""
            UPDATE qr_codes SET is_active = false WHERE barcode = %s
        """, (barcode,))
        
        conn.commit()
        cursor.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'member': {
                'member_id': qr_record['member_id'],
                'name': qr_record['name'],
                'email': qr_record['email'],
                'points': qr_record['points']
            },
            'qr_info': {
                'barcode': qr_record['barcode'],
                'created_at': qr_record['created_at'].isoformat(),
                'expires_at': qr_record['expires_at'].isoformat()
            }
        })
        
    except Exception as e:
        print(f"❌ خطأ في التحقق من QR Code: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})

# ================================
# API Endpoints للملف الشخصي
# ================================

@app.route('/api/user/profile', methods=['GET'])
def get_user_profile():
    """الحصول على بيانات الملف الشخصي للمستخدم"""
    try:
        # الحصول على الإيميل من query parameter أو localStorage
        email = request.args.get('email')
        
        print(f"🔍 طلب جلب بيانات المستخدم - الإيميل: {email}")
        
        if not email:
            print("❌ البريد الإلكتروني مفقود")
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'})
        
        # الاتصال بقاعدة البيانات
        conn = get_db_connection()
        if not conn:
            print("❌ فشل الاتصال بقاعدة البيانات")
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # جلب بيانات المستخدم الحقيقية (مع الأعمدة الجديدة)
        cursor.execute('''
            SELECT id, member_id, full_name, email, phone, birth_date, 
                   points, is_verified, created_at, address, city, district,
                   gender, avatar, bio, occupation
            FROM users 
            WHERE email = %s
        ''', (email,))
        
        user_row = cursor.fetchone()
        conn.close()
        
        print(f"📋 البيانات المجلوبة: {user_row}")
        print(f"📋 نوع البيانات: {type(user_row)}")
        
        if not user_row:
            print(f"❌ المستخدم غير موجود: {email}")
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'})
        
        # بناء بيانات المستخدم - دعم كل من dictionary و tuple
        user_data = {
            'id': user_row.get('id') if isinstance(user_row, dict) else user_row[0],
            'member_id': user_row.get('member_id') if isinstance(user_row, dict) else user_row[1],
            'name': user_row.get('full_name') if isinstance(user_row, dict) else user_row[2],
            'full_name': user_row.get('full_name') if isinstance(user_row, dict) else user_row[2],
            'email': user_row.get('email') if isinstance(user_row, dict) else user_row[3],
            'phone': (user_row.get('phone') if isinstance(user_row, dict) else user_row[4]) or '',
            'birth_date': str((user_row.get('birth_date') if isinstance(user_row, dict) else user_row[5]) or ''),
            'points': (user_row.get('points') if isinstance(user_row, dict) else user_row[6]) or 0,
            'is_verified': user_row.get('is_verified') if isinstance(user_row, dict) else user_row[7],
            'created_at': str((user_row.get('created_at') if isinstance(user_row, dict) else user_row[8]) or ''),
            'address': (user_row.get('address') if isinstance(user_row, dict) else user_row[9]) or '',
            'city': (user_row.get('city') if isinstance(user_row, dict) else user_row[10]) or '',
            'district': (user_row.get('district') if isinstance(user_row, dict) else user_row[11]) or '',
            'gender': (user_row.get('gender') if isinstance(user_row, dict) else user_row[12]) or '',
            'avatar': (user_row.get('avatar') if isinstance(user_row, dict) else user_row[13]) or '',
            'bio': (user_row.get('bio') if isinstance(user_row, dict) else user_row[14]) or '',
            'occupation': (user_row.get('occupation') if isinstance(user_row, dict) else user_row[15]) or ''
        }
        
        points_value = user_data['points']
        created_at_value = user_data['created_at']
        
        # إحصائيات المستخدم
        user_stats = {
            'total_points': points_value,
            'total_visits': 0,
            'total_spent': 0.00,
            'last_visit': created_at_value
        }
        
        print(f"✅ البيانات المرسلة للعميل:")
        print(f"   - الاسم: {user_data['name']}")
        print(f"   - الهاتف: {user_data['phone']}")
        print(f"   - تاريخ الميلاد: {user_data['birth_date']}")
        print(f"   - العنوان: {user_data['address']}")
        print(f"   - النقاط: {user_data['points']}")
        
        return jsonify({
            'success': True,
            'user': user_data,
            'stats': user_stats
        })
        
    except Exception as e:
        print(f"❌ خطأ في الحصول على بيانات المستخدم: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/user/update', methods=['POST'])
def update_user_profile():
    """تحديث بيانات الملف الشخصي"""
    try:
        data = request.get_json()
        print(f"🔍 البيانات المستلمة في /api/user/update: {data}")
        
        # التحقق من وجود البريد الإلكتروني
        if 'email' not in data or not data['email']:
            print("❌ البريد الإلكتروني مفقود من البيانات")
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'})
        
        email = data['email']
        print(f"📧 الإيميل: {email}")
        
        # الاتصال بقاعدة البيانات
        conn = get_db_connection()
        if not conn:
            print("❌ فشل الاتصال بقاعدة البيانات")
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # التحقق من وجود المستخدم
        cursor.execute('SELECT * FROM users WHERE email = %s', (email,))
        user = cursor.fetchone()
        
        if not user:
            print(f"❌ المستخدم غير موجود: {email}")
            conn.close()
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'})
        
        print(f"✅ تم العثور على المستخدم: {user}")
        
        # التحقق من الأعمدة الموجودة في الجدول
        cursor.execute("""
            SELECT column_name 
            FROM information_schema.columns 
            WHERE table_name = 'users'
        """)
        columns_result = cursor.fetchall()
        
        # التعامل مع كل من tuple و dict
        available_columns = []
        for col in columns_result:
            if isinstance(col, dict):
                available_columns.append(col['column_name'])
            elif isinstance(col, (list, tuple)):
                available_columns.append(col[0])
            else:
                available_columns.append(str(col))
        
        print(f"📋 الأعمدة المتاحة في الجدول: {', '.join(available_columns)}")
        
        # تحديد البيانات التي سيتم تحديثها
        update_fields = []
        update_values = []
        
        # التحقق من كل حقل واضافته إذا كان موجوداً
        if 'name' in data and 'full_name' in available_columns:
            update_fields.append('full_name = %s')
            update_values.append(data['name'] or '')
            print(f"📝 سيتم تحديث full_name إلى: {data['name']}")
        
        if 'phone' in data and 'phone' in available_columns:
            update_fields.append('phone = %s')
            phone_value = data['phone'] if data['phone'] and data['phone'].strip() else ''
            update_values.append(phone_value)
            print(f"📞 سيتم تحديث phone إلى: {phone_value}")
        
        if 'birth_date' in data and 'birth_date' in available_columns:
            if data['birth_date'] and data['birth_date'].strip():
                update_fields.append('birth_date = %s')
                update_values.append(data['birth_date'])
                print(f"📅 سيتم تحديث birth_date إلى: {data['birth_date']}")
            else:
                print("⚠️ تم تجاهل birth_date لأنه فارغ")
        
        if 'address' in data and 'address' in available_columns:
            update_fields.append('address = %s')
            address_value = data['address'] if data['address'] else None
            update_values.append(address_value)
            print(f"🏠 سيتم تحديث address إلى: {address_value}")
        elif 'address' in data:
            print(f"⚠️ تم تجاهل address - العمود غير موجود في الجدول")
        
        if 'city' in data and 'city' in available_columns:
            update_fields.append('city = %s')
            update_values.append(data['city'] or None)
            print(f"🏙️ سيتم تحديث city إلى: {data['city']}")
        
        if 'district' in data and 'district' in available_columns:
            update_fields.append('district = %s')
            update_values.append(data['district'] or None)
            print(f"🏘️ سيتم تحديث district إلى: {data['district']}")
        
        if 'gender' in data and 'gender' in available_columns:
            update_fields.append('gender = %s')
            update_values.append(data['gender'] or None)
            print(f"👤 سيتم تحديث gender إلى: {data['gender']}")
        
        if 'avatar' in data and 'avatar' in available_columns:
            update_fields.append('avatar = %s')
            update_values.append(data['avatar'] or None)
            print(f"🖼️ سيتم تحديث avatar إلى: {data['avatar']}")
        
        if 'bio' in data and 'bio' in available_columns:
            update_fields.append('bio = %s')
            update_values.append(data['bio'] or None)
            print(f"📝 سيتم تحديث bio إلى: {data['bio']}")
        
        if 'occupation' in data and 'occupation' in available_columns:
            update_fields.append('occupation = %s')
            update_values.append(data['occupation'] or None)
            print(f"💼 سيتم تحديث occupation إلى: {data['occupation']}")
        
        print(f"🔄 الحقول التي سيتم تحديثها: {update_fields}")
        print(f"🔄 القيم: {update_values}")
        
        if update_fields:
            update_values.append(email)
            query = f"UPDATE users SET {', '.join(update_fields)} WHERE email = %s"
            
            print(f"🔍 SQL Query: {query}")
            print(f"🔍 Values: {tuple(update_values)}")
            
            try:
                cursor.execute(query, tuple(update_values))
                rows_affected = cursor.rowcount
                conn.commit()
                
                print(f"✅ تم تحديث {rows_affected} صف للمستخدم: {email}")
                print(f"📊 الحقول المحدثة: {', '.join([f.split(' = ')[0] for f in update_fields])}")
                
                if rows_affected == 0:
                    print("⚠️ تحذير: لم يتم تحديث أي صف!")
                
            except Exception as update_error:
                print(f"❌ خطأ في تنفيذ UPDATE: {str(update_error)}")
                conn.rollback()
                raise
        else:
            print("⚠️ لا توجد حقول للتحديث")
        
        # الحصول على البيانات المحدثة - استخدام الأعمدة المتاحة فقط
        print(f"🔍 جلب البيانات المحدثة للمستخدم: {email}")
        
        # بناء SELECT بناءً على الأعمدة المتاحة
        select_columns = ['id', 'member_id', 'full_name', 'email', 'points', 'is_verified', 'created_at']
        optional_columns = ['phone', 'birth_date', 'address', 'city', 'district', 'gender', 'avatar', 'bio', 'occupation']
        
        for col in optional_columns:
            if col in available_columns:
                select_columns.append(col)
        
        select_query = f"SELECT {', '.join(select_columns)} FROM users WHERE email = %s"
        print(f"🔍 SELECT Query: {select_query}")
        
        cursor.execute(select_query, (email,))
        updated_user = cursor.fetchone()
        
        if not updated_user:
            print("❌ المستخدم غير موجود بعد التحديث")
            conn.close()
            return jsonify({'success': False, 'error': 'المستخدم غير موجود بعد التحديث'})
        
        print(f"📋 البيانات بعد التحديث: {updated_user}")
        conn.close()
        
        # بناء البيانات - updated_user هو RealDictRow يمكن الوصول له كـ dictionary
        user_data = {
            'id': updated_user.get('id'),
            'member_id': updated_user.get('member_id'),
            'name': updated_user.get('full_name', ''),
            'full_name': updated_user.get('full_name', ''),
            'email': updated_user.get('email', ''),
            'points': updated_user.get('points', 0),
            'is_verified': updated_user.get('is_verified', False),
            'created_at': str(updated_user.get('created_at', '')),
            'phone': updated_user.get('phone', ''),
            'birth_date': str(updated_user.get('birth_date', '')),
            'address': updated_user.get('address', ''),
            'city': updated_user.get('city', ''),
            'district': updated_user.get('district', ''),
            'gender': updated_user.get('gender', ''),
            'avatar': updated_user.get('avatar', ''),
            'bio': updated_user.get('bio', ''),
            'occupation': updated_user.get('occupation', '')
        }
        
        print(f"✅ البيانات النهائية المرسلة للعميل: {user_data}")
        
        return jsonify({
            'success': True,
            'message': 'تم تحديث البيانات بنجاح',
            'user': user_data
        })
        
    except Exception as e:
        error_type = type(e).__name__
        error_msg = str(e)
        print(f"❌ خطأ في تحديث الملف الشخصي: {error_type}: {error_msg}")
        import traceback
        traceback.print_exc()
        
        return jsonify({
            'success': False,
            'error': f'حدث خطأ في التحديث: {error_msg}',
            'error_type': error_type
        })

@app.route('/test_profile_update')
def test_profile_update_page():
    """صفحة اختبار تحديث البيانات"""
    with open('test_profile_update.html', 'r', encoding='utf-8') as f:
        return f.read()

@app.route('/test_update_api', methods=['GET', 'POST'])
def test_update_api():
    """اختبار API تحديث البيانات"""
    if request.method == 'GET':
        return '''
        <h2>اختبار API تحديث البيانات</h2>
        <form method="POST" action="/test_update_api">
            <p>الإيميل: <input type="email" name="email" value="test@example.com" required></p>
            <p>الاسم: <input type="text" name="name" value="اسم جديد"></p>
            <p>الهاتف: <input type="text" name="phone" value="+966512345678"></p>
            <p>تاريخ الميلاد: <input type="date" name="birth_date" value="1990-01-01"></p>
            <p>العنوان: <input type="text" name="address" value="عنوان جديد"></p>
            <p><button type="submit">اختبار التحديث</button></p>
        </form>
        '''
    
    # POST request - اختبار API
    form_data = {
        'email': request.form.get('email'),
        'name': request.form.get('name'),
        'phone': request.form.get('phone'),
        'birth_date': request.form.get('birth_date'),
        'address': request.form.get('address')
    }
    
    # استدعاء API محلياً
    with app.test_client() as client:
        response = client.post('/api/user/update', 
                             data=json.dumps(form_data),
                             content_type='application/json')
        result = response.get_json()
    
    return f'''
    <h2>نتيجة الاختبار</h2>
    <h3>البيانات المرسلة:</h3>
    <pre>{json.dumps(form_data, indent=2, ensure_ascii=False)}</pre>
    
    <h3>استجابة API:</h3>
    <pre>{json.dumps(result, indent=2, ensure_ascii=False)}</pre>
    
    <h3>Status Code:</h3>
    <p>{response.status_code}</p>
    
    <a href="/test_update_api">اختبار آخر</a>
    '''

@app.route('/api/user/stats', methods=['GET'])
def get_user_stats():
    """الحصول على إحصائيات المستخدم"""
    try:
        # TODO: يجب الحصول على الإحصائيات من قاعدة البيانات
        # بيانات تجريبية
        stats = {
            'total_points': 1250,
            'available_points': 1250,
            'expired_points': 500,
            'total_visits': 24,
            'total_spent': 2500.00,
            'current_level': 'gold',
            'next_level': 'platinum',
            'points_to_next_level': 500,
            'member_since': '2024-01-01',
            'last_transaction': '2024-10-01T12:00:00'
        }
        
        return jsonify({
            'success': True,
            'stats': stats
        })
        
    except Exception as e:
        print(f"❌ خطأ في الحصول على إحصائيات المستخدم: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})

# تشغيل الترحيلات عند تحميل التطبيق (للعمل مع Gunicorn)
try:
    from db_migrations import run_migrations
    print("🔄 تشغيل ترحيلات قاعدة البيانات عند بدء التطبيق...")
    run_migrations()
    print("✅ تم تطبيق الترحيلات بنجاح")
except Exception as migrate_error:
    print(f"⚠️ تحذير في تشغيل ترحيلات البداية: {str(migrate_error)}")

# ==================== نظام تغيير كلمة المرور ====================

@app.route('/api/security/request-password-change', methods=['POST'])
def request_password_change():
    """طلب رمز تحقق لتغيير كلمة المرور"""
    try:
        data = request.get_json()
        email = data.get('email')
        
        if not email:
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # التحقق من وجود المستخدم
        cursor.execute('SELECT id, full_name FROM users WHERE email = %s', (email,))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'})
        
        # توليد رمز تحقق
        code = generate_verification_code()
        expires_at = datetime.now() + timedelta(minutes=10)
        
        # حفظ الرمز في قاعدة البيانات
        cursor.execute('''
            INSERT INTO password_reset_codes (user_id, email, code, expires_at)
            VALUES (%s, %s, %s, %s)
        ''', (user['id'], email, code, expires_at))
        
        conn.commit()
        conn.close()
        
        # إرسال الرمز عبر البريد
        user_name = user.get('full_name', 'عزيزي العميل')
        success = send_verification_code(email, code, code_type='password_reset', user_name=user_name)
        
        if success:
            print(f"✅ تم إرسال رمز تغيير كلمة المرور إلى: {email}")
            return jsonify({
                'success': True,
                'message': 'تم إرسال رمز التحقق إلى بريدك الإلكتروني'
            })
        else:
            return jsonify({
                'success': False,
                'error': 'فشل في إرسال رمز التحقق'
            })
            
    except Exception as e:
        print(f"❌ خطأ في طلب تغيير كلمة المرور: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/security/verify-password-code', methods=['POST'])
def verify_password_code():
    """التحقق من رمز تغيير كلمة المرور"""
    try:
        data = request.get_json()
        email = data.get('email')
        code = data.get('code')
        
        if not email or not code:
            return jsonify({'success': False, 'error': 'البريد والرمز مطلوبان'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # التحقق من الرمز
        cursor.execute('''
            SELECT id, expires_at, is_used 
            FROM password_reset_codes 
            WHERE email = %s AND code = %s
            ORDER BY created_at DESC
            LIMIT 1
        ''', (email, code))
        
        reset_code = cursor.fetchone()
        
        if not reset_code:
            conn.close()
            return jsonify({'success': False, 'error': 'رمز التحقق غير صحيح'})
        
        if reset_code['is_used']:
            conn.close()
            return jsonify({'success': False, 'error': 'تم استخدام هذا الرمز مسبقاً'})
        
        if datetime.now() > reset_code['expires_at']:
            conn.close()
            return jsonify({'success': False, 'error': 'انتهت صلاحية الرمز'})
        
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'رمز التحقق صحيح',
            'code_id': reset_code['id']
        })
        
    except Exception as e:
        print(f"❌ خطأ في التحقق من الرمز: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/security/change-password', methods=['POST'])
def change_password():
    """تغيير كلمة المرور"""
    try:
        data = request.get_json()
        email = data.get('email')
        code = data.get('code')
        new_password = data.get('new_password')
        
        if not email or not code or not new_password:
            return jsonify({'success': False, 'error': 'جميع الحقول مطلوبة'})
        
        if len(new_password) < 6:
            return jsonify({'success': False, 'error': 'كلمة المرور يجب أن تكون 6 أحرف على الأقل'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # التحقق من الرمز مرة أخرى
        cursor.execute('''
            SELECT id, user_id, expires_at, is_used 
            FROM password_reset_codes 
            WHERE email = %s AND code = %s
            ORDER BY created_at DESC
            LIMIT 1
        ''', (email, code))
        
        reset_code = cursor.fetchone()
        
        if not reset_code or reset_code['is_used'] or datetime.now() > reset_code['expires_at']:
            conn.close()
            return jsonify({'success': False, 'error': 'رمز التحقق غير صالح'})
        
        # تشفير كلمة المرور الجديدة
        hashed_password = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        
        # تحديث كلمة المرور
        cursor.execute('''
            UPDATE users 
            SET password = %s, updated_at = CURRENT_TIMESTAMP 
            WHERE id = %s
        ''', (hashed_password, reset_code['user_id']))
        
        # تحديث حالة الرمز
        cursor.execute('''
            UPDATE password_reset_codes 
            SET is_used = TRUE, used_at = CURRENT_TIMESTAMP 
            WHERE id = %s
        ''', (reset_code['id'],))
        
        conn.commit()
        conn.close()
        
        print(f"✅ تم تغيير كلمة المرور للمستخدم: {email}")
        
        return jsonify({
            'success': True,
            'message': 'تم تغيير كلمة المرور بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في تغيير كلمة المرور: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})

# ==================== نظام إدارة الجلسات ====================

def get_location_from_ip(ip_address):
    """الحصول على الموقع الجغرافي من عنوان IP"""
    try:
        # تجاهل IPs المحلية
        if ip_address in ['127.0.0.1', 'localhost', '::1'] or ip_address.startswith('192.168.') or ip_address.startswith('10.'):
            return {'city': 'محلي', 'country': 'Saudi Arabia'}
        
        # استخدام خدمة مجانية للـ GeoIP
        response = requests.get(f'http://ip-api.com/json/{ip_address}?fields=country,city,status', timeout=3)
        
        if response.status_code == 200:
            data = response.json()
            if data.get('status') == 'success':
                return {
                    'city': data.get('city', 'غير معروف'),
                    'country': data.get('country', 'غير معروف')
                }
    except Exception as e:
        print(f"⚠️ فشل في الحصول على الموقع من IP {ip_address}: {str(e)}")
    
    # القيمة الافتراضية
    return {'city': 'غير معروف', 'country': 'Saudi Arabia'}

def parse_user_agent(user_agent_string):
    """تحليل معلومات المتصفح والجهاز من User Agent - بدون قيم فارغة"""
    if not user_agent_string:
        return {
            'device_type': 'Unknown',
            'device_name': 'Unknown Device',
            'browser': 'Unknown Browser',
            'os': 'Unknown OS'
        }
    
    ua = user_agent_string.lower()
    
    # نوع الجهاز - مع معالجة جميع الحالات
    if 'mobile' in ua or 'android' in ua or 'iphone' in ua:
        device_type = 'Mobile'
    elif 'tablet' in ua or 'ipad' in ua:
        device_type = 'Tablet'
    elif 'smart-tv' in ua or 'smarttv' in ua:
        device_type = 'Smart TV'
    elif 'bot' in ua or 'crawler' in ua or 'spider' in ua:
        device_type = 'Bot'
    else:
        device_type = 'Desktop'
    
    # المتصفح - مع معالجة جميع المتصفحات الشائعة
    if 'edg' in ua or 'edge' in ua:
        browser = 'Microsoft Edge'
    elif 'chrome' in ua and 'edg' not in ua:
        browser = 'Google Chrome'
    elif 'safari' in ua and 'chrome' not in ua:
        browser = 'Safari'
    elif 'firefox' in ua or 'fxios' in ua:
        browser = 'Firefox'
    elif 'opera' in ua or 'opr' in ua:
        browser = 'Opera'
    elif 'brave' in ua:
        browser = 'Brave'
    elif 'samsung' in ua:
        browser = 'Samsung Internet'
    elif 'ucbrowser' in ua:
        browser = 'UC Browser'
    elif 'msie' in ua or 'trident' in ua:
        browser = 'Internet Explorer'
    else:
        browser = 'Unknown Browser'
    
    # نظام التشغيل - مع معالجة جميع الأنظمة
    if 'windows nt 10' in ua:
        os_name = 'Windows 10/11'
    elif 'windows nt 6.3' in ua:
        os_name = 'Windows 8.1'
    elif 'windows nt 6.2' in ua:
        os_name = 'Windows 8'
    elif 'windows nt 6.1' in ua:
        os_name = 'Windows 7'
    elif 'windows' in ua:
        os_name = 'Windows'
    elif 'mac os x' in ua or 'macos' in ua:
        os_name = 'macOS'
    elif 'linux' in ua and 'android' not in ua:
        os_name = 'Linux'
    elif 'android' in ua:
        # محاولة استخراج رقم الإصدار
        import re
        version_match = re.search(r'android ([0-9.]+)', ua)
        if version_match:
            os_name = f'Android {version_match.group(1)}'
        else:
            os_name = 'Android'
    elif 'iphone' in ua or 'ipad' in ua or 'ipod' in ua:
        # محاولة استخراج رقم إصدار iOS
        import re
        version_match = re.search(r'os ([0-9_]+)', ua)
        if version_match:
            ios_version = version_match.group(1).replace('_', '.')
            os_name = f'iOS {ios_version}'
        else:
            os_name = 'iOS'
    elif 'cros' in ua:
        os_name = 'Chrome OS'
    else:
        os_name = 'Unknown OS'
    
    # اسم الجهاز - مع معالجة جميع الحالات بدون null
    if 'iOS' in os_name:
        if 'iphone' in ua:
            device_name = 'iPhone'
        elif 'ipad' in ua:
            device_name = 'iPad'
        elif 'ipod' in ua:
            device_name = 'iPod'
        else:
            device_name = 'Apple Device'
    elif 'Android' in os_name:
        # محاولة معرفة الشركة المصنعة
        if 'samsung' in ua:
            device_name = 'Samsung Device'
        elif 'huawei' in ua:
            device_name = 'Huawei Device'
        elif 'xiaomi' in ua:
            device_name = 'Xiaomi Device'
        elif 'oppo' in ua:
            device_name = 'OPPO Device'
        else:
            device_name = 'Android Device'
    elif device_type == 'Bot':
        device_name = 'Bot/Crawler'
    elif device_type == 'Smart TV':
        device_name = 'Smart TV'
    else:
        # Desktop أو Unknown
        if browser != 'Unknown Browser' and os_name != 'Unknown OS':
            device_name = f'{browser} on {os_name}'
        elif browser != 'Unknown Browser':
            device_name = browser
        elif os_name != 'Unknown OS':
            device_name = os_name
        else:
            device_name = 'Unknown Device'
    
    # التأكد من عدم وجود قيم فارغة أو None
    return {
        'device_type': device_type or 'Unknown',
        'device_name': device_name or 'Unknown Device',
        'browser': browser or 'Unknown Browser',
        'os': os_name or 'Unknown OS'
    }

@app.route('/api/security/sessions', methods=['GET'])
def get_user_sessions():
    """الحصول على جميع جلسات المستخدم - مع تنظيف الجلسات القديمة تلقائياً"""
    try:
        email = request.args.get('email')
        
        if not email:
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # ✅ ربط صارم بالمستخدم - الحصول على user_id فقط
        cursor.execute('SELECT id FROM users WHERE email = %s', (email,))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'})
        
        user_id = user['id']
        print(f"🔐 جلب جلسات المستخدم user_id={user_id}")
        
        # 🧹 تنظيف الجلسات القديمة (غير نشطة لأكثر من 30 يوم)
        try:
            cursor.execute('''
                UPDATE user_sessions 
                SET is_active = FALSE 
                WHERE user_id = %s 
                AND is_active = TRUE 
                AND last_activity < NOW() - INTERVAL '30 days'
            ''', (user_id,))
            expired_count = cursor.rowcount
            if expired_count > 0:
                print(f"🧹 تم تعطيل {expired_count} جلسة منتهية الصلاحية")
                conn.commit()
        except Exception as cleanup_error:
            print(f"⚠️ تحذير في تنظيف الجلسات: {str(cleanup_error)}")
        
        # ✅ الحصول على جميع الجلسات النشطة - ربط صارم بـ user_id
        cursor.execute('''
            SELECT id, device_name, device_type, browser, os, 
                   ip_address, location_city, location_country,
                   login_time, last_activity, is_active
            FROM user_sessions 
            WHERE user_id = %s AND is_active = TRUE
            ORDER BY last_activity DESC
        ''', (user_id,))
        
        sessions = cursor.fetchall()
        conn.close()
        
        # تحويل إلى قائمة
        sessions_list = []
        for session in sessions:
            sessions_list.append({
                'id': session['id'],
                'device_name': session['device_name'] or 'Unknown Device',
                'device_type': session['device_type'] or 'Unknown',
                'browser': session['browser'] or 'Unknown',
                'os': session['os'] or 'Unknown',
                'ip_address': session['ip_address'] or 'N/A',
                'location': f"{session['location_city'] or ''}, {session['location_country'] or ''}".strip(', ') or 'Unknown',
                'login_time': str(session['login_time']) if session['login_time'] else '',
                'last_activity': str(session['last_activity']) if session['last_activity'] else '',
                'is_current': False  # سيتم تحديدها من جانب العميل
            })
        
        return jsonify({
            'success': True,
            'sessions': sessions_list
        })
        
    except Exception as e:
        print(f"❌ خطأ في الحصول على الجلسات: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/security/sessions/<int:session_id>', methods=['DELETE'])
def delete_session(session_id):
    """حذف جلسة معينة"""
    try:
        email = request.args.get('email')
        
        if not email:
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # الحصول على user_id
        cursor.execute('SELECT id FROM users WHERE email = %s', (email,))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'})
        
        user_id = user['id']
        print(f"🗑️ طلب حذف الجلسة {session_id} للمستخدم user_id={user_id}")
        
        # ✅ التحقق من أن الجلسة تخص هذا المستخدم فعلاً (ربط صارم)
        cursor.execute('''
            SELECT id, session_token FROM user_sessions 
            WHERE id = %s AND user_id = %s
        ''', (session_id, user_id))
        
        session = cursor.fetchone()
        
        if not session:
            conn.close()
            return jsonify({'success': False, 'error': 'الجلسة غير موجودة أو لا تخصك'})
        
        # 🔒 حذف الجلسة نهائياً (DELETE بدلاً من UPDATE)
        try:
            cursor.execute('''
                DELETE FROM user_sessions 
                WHERE id = %s AND user_id = %s
            ''', (session_id, user_id))
            
            rows_affected = cursor.rowcount  # ✅ الحصول عليه قبل commit
            conn.commit()
            
            print(f"📊 عدد الصفوف المحذوفة: {rows_affected}")
            
            # ✅ التحقق من نجاح العملية
            if rows_affected > 0:
                print(f"✅ تم حذف الجلسة {session_id} نهائياً للمستخدم {email}")
                conn.close()
                return jsonify({
                    'success': True,
                    'message': 'تم حذف الجلسة بنجاح'
                })
            else:
                print(f"⚠️ لم يتم حذف أي صف - session_id={session_id}, user_id={user_id}")
                conn.close()
                return jsonify({'success': False, 'error': 'لم يتم العثور على الجلسة'})
                
        except Exception as delete_error:
            print(f"❌ خطأ في DELETE: {str(delete_error)}")
            conn.rollback()
            conn.close()
            return jsonify({'success': False, 'error': f'خطأ في الحذف: {str(delete_error)}'})
        
    except Exception as e:
        print(f"❌ خطأ في حذف الجلسة: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': f'خطأ في الحذف: {str(e)}'})

@app.route('/api/security/sessions/logout-all', methods=['POST'])
def logout_all_devices():
    """تسجيل الخروج من جميع الأجهزة - إبطال جميع الجلسات"""
    try:
        data = request.get_json()
        email = data.get('email')
        
        if not email:
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # ✅ الحصول على user_id - ربط صارم
        cursor.execute('SELECT id FROM users WHERE email = %s', (email,))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'})
        
        user_id = user['id']
        print(f"🚪 طلب تسجيل خروج من جميع الأجهزة للمستخدم user_id={user_id}")
        
        # 🔒 حذف جميع الجلسات النشطة نهائياً
        cursor.execute('''
            DELETE FROM user_sessions 
            WHERE user_id = %s AND is_active = TRUE
        ''', (user_id,))
        
        sessions_count = cursor.rowcount
        conn.commit()
        conn.close()
        
        print(f"✅ تم حذف {sessions_count} جلسة وتسجيل الخروج من جميع الأجهزة للمستخدم {email}")
        
        return jsonify({
            'success': True,
            'message': f'تم تسجيل الخروج من {sessions_count} جهاز بنجاح',
            'sessions_count': sessions_count
        })
        
    except Exception as e:
        print(f"❌ خطأ في تسجيل الخروج من جميع الأجهزة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/security/sessions/create', methods=['POST'])
def create_session():
    """إنشاء جلسة جديدة عند تسجيل الدخول"""
    try:
        data = request.get_json()
        email = data.get('email')
        
        if not email:
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'})
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'})
        
        cursor = conn.cursor()
        
        # الحصول على user_id
        cursor.execute('SELECT id FROM users WHERE email = %s', (email,))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'})
        
        # الحصول على معلومات الجهاز
        user_agent = request.headers.get('User-Agent', '')
        ip_address = request.remote_addr
        
        device_info = parse_user_agent(user_agent)
        
        # توليد session token
        session_token = secrets.token_urlsafe(32)
        
        # إنشاء الجلسة
        cursor.execute('''
            INSERT INTO user_sessions 
            (user_id, session_token, device_name, device_type, browser, os, 
             ip_address, user_agent, login_time, last_activity)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            RETURNING id
        ''', (user['id'], session_token, device_info['device_name'], 
              device_info['device_type'], device_info['browser'], 
              device_info['os'], ip_address, user_agent))
        
        session = cursor.fetchone()
        conn.commit()
        conn.close()
        
        print(f"✅ تم إنشاء جلسة جديدة للمستخدم {email}")
        
        return jsonify({
            'success': True,
            'session_token': session_token,
            'session_id': session['id']
        })
        
    except Exception as e:
        print(f"❌ خطأ في إنشاء الجلسة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})


# ==================== MY CARD API ====================

@app.route('/mycard')
def mycard_page():
    """صفحة بطاقتي الرقمية"""
    return render_template('mycard.html')

@app.route('/api/user/card', methods=['GET'])
def get_user_card():
    """جلب بيانات البطاقة الرقمية للمستخدم"""
    try:
        # الحصول على الإيميل من query parameter (نفس طريقة profile)
        email = request.args.get('email')
        
        print(f"🪪 طلب بيانات البطاقة - الإيميل: {email}")
        
        if not email:
            print("❌ البريد الإلكتروني مفقود")
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            print("❌ فشل الاتصال بقاعدة البيانات")
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب بيانات المستخدم
        cursor.execute('''
            SELECT id, member_id, full_name, email, phone, 
                   points, created_at, birth_date, address, city, avatar,
                   account_frozen, hide_balance, disable_qr, scan_notification
            FROM users
            WHERE email = %s
        ''', (email,))
        
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            print(f"❌ المستخدم غير موجود: {email}")
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'}), 404
        
        print(f"✅ تم جلب بيانات البطاقة للمستخدم: {user['full_name']}")
        
        # حساب مستوى العضوية
        points = user['points']
        if points >= 10000:
            level = 'diamond'
            level_name = 'ماسي'
        elif points >= 5000:
            level = 'platinum'
            level_name = 'بلاتيني'
        elif points >= 2000:
            level = 'gold'
            level_name = 'ذهبي'
        elif points >= 500:
            level = 'silver'
            level_name = 'فضي'
        else:
            level = 'bronze'
            level_name = 'نحاسي'
        
        # تحضير البيانات
        card_data = {
            'id': user['id'],
            'member_id': user['member_id'],
            'full_name': user['full_name'],
            'email': user['email'],
            'phone': user['phone'],
            'points': user['points'],
            'balance_sar': round(user['points'] * 0.018314, 2),
            'created_at': user['created_at'].isoformat() if user['created_at'] else None,
            'birth_date': user['birth_date'].isoformat() if user['birth_date'] else None,
            'address': user['address'],
            'city': user['city'],
            'avatar': user['avatar'],
            'membership_level': level,
            'membership_level_name': level_name,
            'qr_code_data': {
                'member_id': user['member_id'],
                'user_id': user['id'],
                'type': 'loyalty_card'
            }
        }
        
        conn.close()
        return jsonify(card_data)
        
    except Exception as e:
        print(f"❌ خطأ في جلب بيانات البطاقة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/mycard/share', methods=['POST'])
def create_advanced_share_link():
    """إنشاء رابط مشاركة متقدم مع خيارات الأمان"""
    try:
        data = request.json
        email = data.get('email')
        card_id = data.get('card_id')
        duration_seconds = data.get('duration_seconds', 3600)
        password = data.get('password', '')
        single_use = data.get('single_use', False)
        
        # التحقق من البيانات
        if not email or not card_id:
            return jsonify({'success': False, 'error': 'البيانات غير مكتملة'}), 400
        
        # التحقق من مدة الصلاحية (حد أقصى 3 ساعات)
        if duration_seconds > 10800:  # 3 * 3600
            return jsonify({'success': False, 'error': 'الحد الأقصى للصلاحية هو 3 ساعات'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب بيانات المستخدم
        cursor.execute('SELECT id, member_id FROM users WHERE email = %s', (email,))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'}), 404
        
        # التحقق من عدد الروابط النشطة (حد أقصى 10)
        cursor.execute('''
            SELECT COUNT(*) as count FROM shared_cards 
            WHERE user_id = %s AND expires_at > NOW() AND used = FALSE
        ''', (user['id'],))
        
        active_count = cursor.fetchone()['count']
        if active_count >= 10:
            conn.close()
            return jsonify({'success': False, 'error': 'وصلت للحد الأقصى من الروابط النشطة (10)'}), 429
        
        # إنشاء token آمن
        share_token = secrets.token_urlsafe(24)
        
        # تشفير كلمة السر إذا وُجدت
        password_hash = None
        if password:
            password_hash = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        
        # حساب تاريخ الانتهاء
        expires_at = datetime.now() + timedelta(seconds=duration_seconds)
        
        # حفظ في قاعدة البيانات
        cursor.execute('''
            INSERT INTO shared_cards 
            (user_id, card_id, token, password_hash, is_single_use, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id
        ''', (user['id'], card_id, share_token, password_hash, single_use, expires_at))
        
        share_id = cursor.fetchone()['id']
        conn.commit()
        conn.close()
        
        # بناء الرابط
        share_url = f"https://roger-burger.app/shared-card?token={share_token}"
        
        print(f"🔗 تم إنشاء رابط مشاركة متقدم للمستخدم {user['id']} - ID: {share_id}")
        
        return jsonify({
            'success': True,
            'url': share_url,
            'token': share_token,
            'expires_in': duration_seconds,
            'protected': password_hash is not None,
            'single_use': single_use
        })
        
    except Exception as e:
        print(f"❌ خطأ في إنشاء رابط المشاركة: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'حدث خطأ في إنشاء الرابط'}), 500


@app.route('/api/mycard/share-links', methods=['GET'])
def get_user_share_links():
    """جلب جميع روابط المشاركة للمستخدم"""
    try:
        email = request.args.get('email')
        
        if not email:
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب ID المستخدم
        cursor.execute('SELECT id FROM users WHERE email = %s', (email,))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'}), 404
        
        # جلب جميع الروابط (النشطة والمنتهية)
        cursor.execute('''
            SELECT 
                id,
                token,
                password_hash IS NOT NULL as has_password,
                is_single_use,
                used,
                created_at,
                expires_at,
                views,
                expires_at > NOW() as is_active
            FROM shared_cards 
            WHERE user_id = %s
            ORDER BY created_at DESC
            LIMIT 50
        ''', (user['id'],))
        
        links = cursor.fetchall()
        conn.close()
        
        # تحويل البيانات للـ JSON
        result_links = []
        for link in links:
            result_links.append({
                'id': link['id'],
                'token': link['token'],
                'url': f"https://roger-burger.app/shared-card?token={link['token']}",
                'has_password': link['has_password'],
                'is_single_use': link['is_single_use'],
                'used': link['used'],
                'created_at': link['created_at'].isoformat() if link['created_at'] else None,
                'expires_at': link['expires_at'].isoformat() if link['expires_at'] else None,
                'views': link['views'],
                'is_active': link['is_active']
            })
        
        return jsonify({
            'success': True,
            'links': result_links,
            'total': len(result_links)
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب الروابط: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'حدث خطأ في جلب الروابط'}), 500


@app.route('/api/mycard/share-links/<int:link_id>', methods=['DELETE'])
def delete_share_link(link_id):
    """حذف رابط مشاركة محدد"""
    try:
        data = request.json
        email = data.get('email')
        
        if not email:
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب ID المستخدم
        cursor.execute('SELECT id FROM users WHERE email = %s', (email,))
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'}), 404
        
        # حذف الرابط (فقط إذا كان يملكه المستخدم)
        cursor.execute('''
            DELETE FROM shared_cards 
            WHERE id = %s AND user_id = %s
        ''', (link_id, user['id']))
        
        if cursor.rowcount == 0:
            conn.close()
            return jsonify({'success': False, 'error': 'الرابط غير موجود أو لا تملك صلاحية حذفه'}), 404
        
        conn.commit()
        conn.close()
        
        print(f"🗑️ تم حذف رابط المشاركة {link_id} من قبل المستخدم {user['id']}")
        
        return jsonify({
            'success': True,
            'message': 'تم حذف الرابط بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في حذف الرابط: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'حدث خطأ في حذف الرابط'}), 500


@app.route('/api/user/account/freeze', methods=['POST'])
def freeze_account():
    """تجميد/إلغاء تجميد الحساب مؤقتاً"""
    try:
        data = request.json
        email = data.get('email')
        freeze = data.get('freeze', False)
        
        if not email:
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال بقاعدة البيانات'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # تحديث حالة account_frozen
        cursor.execute('''
            UPDATE users 
            SET account_frozen = %s
            WHERE email = %s
        ''', (freeze, email))
        
        if cursor.rowcount == 0:
            conn.close()
            return jsonify({'success': False, 'error': 'المستخدم غير موجود'}), 404
        
        conn.commit()
        conn.close()
        
        status = 'مُجمّد' if freeze else 'نشط'
        print(f"🧊 تم تحديث حالة الحساب إلى: {status}")
        
        return jsonify({
            'success': True,
            'frozen': freeze,
            'message': 'تم تجميد الحساب' if freeze else 'تم إلغاء تجميد الحساب'
        })
        
    except Exception as e:
        print(f"❌ خطأ في تجميد الحساب: {str(e)}")
        return jsonify({'success': False, 'error': 'حدث خطأ في تحديث الحالة'}), 500


@app.route('/api/user/privacy-settings', methods=['POST'])
def update_privacy_settings():
    """تحديث إعدادات الخصوصية"""
    try:
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'غير مصرح'}), 401
        
        data = request.json
        
        conn = get_db_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب معرف المستخدم
        cursor.execute('''
            SELECT user_id FROM user_sessions 
            WHERE session_token = %s AND is_active = TRUE
        ''', (token,))
        
        session = cursor.fetchone()
        if not session:
            conn.close()
            return jsonify({'success': False, 'error': 'جلسة غير صالحة'}), 401
        
        user_id = session['user_id']
        
        # تحديث الإعدادات
        cursor.execute('''
            UPDATE users 
            SET hide_balance = %s, 
                disable_qr = %s, 
                scan_notification = %s
            WHERE id = %s
        ''', (
            data.get('hideBalance', False),
            data.get('disableQR', False),
            data.get('scanNotification', True),
            user_id
        ))
        
        conn.commit()
        conn.close()
        
        print(f"🔒 تم تحديث إعدادات الخصوصية للمستخدم {user_id}")
        
        return jsonify({
            'success': True,
            'message': 'تم تحديث إعدادات الخصوصية'
        })
        
    except Exception as e:
        print(f"❌ خطأ في تحديث إعدادات الخصوصية: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/qr/scan', methods=['POST'])
def scan_qr_code():
    """معالجة مسح QR Code وإرسال إشعار"""
    try:
        data = request.json
        member_id = data.get('member_id')
        pos_device = data.get('pos_device', 'Unknown')
        
        print(f"📱 تم مسح QR Code للعضوية: {member_id} من جهاز: {pos_device}")
        
        conn = get_db_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب بيانات المستخدم
        cursor.execute('''
            SELECT id, full_name, email, scan_notification, disable_qr 
            FROM users 
            WHERE member_id = %s
        ''', (member_id,))
        
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'error': 'عضوية غير موجودة'}), 404
        
        # التحقق من حالة QR
        if user['disable_qr']:
            conn.close()
            return jsonify({
                'success': False, 
                'error': 'رمز QR معطل من قبل المستخدم'
            }), 403
        
        # تسجيل عملية المسح
        cursor.execute('''
            INSERT INTO qr_scans (user_id, member_id, pos_device, scanned_at)
            VALUES (%s, %s, %s, %s)
        ''', (user['id'], member_id, pos_device, datetime.now()))
        
        # إرسال إشعار إذا كان مفعل
        if user['scan_notification']:
            cursor.execute('''
                INSERT INTO notifications (user_id, user_email, type, title, message, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
            ''', (
                user['id'],
                user['email'],
                'qr_scan',
                '🔍 تم مسح بطاقتك',
                f'تم مسح بطاقتك من جهاز POS: {pos_device}',
                datetime.now()
            ))
            
            print(f"📬 تم إرسال إشعار للمستخدم {user['full_name']}")
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'user_name': user['full_name'],
            'message': 'تم مسح البطاقة بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في معالجة مسح QR: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ==================== SHARED CARD ENDPOINTS ====================

@app.route('/shared-card')
def shared_card_page():
    """صفحة عرض البطاقة المشتركة"""
    return render_template('shared_card.html')


@app.route('/api/shared-card/<token>', methods=['GET'])
def get_shared_card(token):
    """جلب بيانات البطاقة المشتركة"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب معلومات الرابط المشترك
        cursor.execute('''
            SELECT sc.*, u.member_id, u.full_name, u.points, u.created_at
            FROM shared_cards sc
            JOIN users u ON sc.user_id = u.id
            WHERE sc.token = %s
        ''', (token,))
        
        share = cursor.fetchone()
        
        if not share:
            conn.close()
            return jsonify({'success': False, 'error': 'الرابط غير موجود'}), 404
        
        # التحقق من الصلاحية (مع timezone awareness)
        from datetime import timezone
        now_utc = datetime.now(timezone.utc)
        expires_at = share['expires_at']
        
        # إذا كان expires_at naive، أضف timezone
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        
        if expires_at < now_utc:
            conn.close()
            return jsonify({'success': False, 'error': 'انتهت صلاحية الرابط'}), 410
        
        # التحقق من الاستخدام
        if share['is_single_use'] and share['used']:
            conn.close()
            return jsonify({'success': False, 'error': 'تم استخدام الرابط مسبقاً'}), 410
        
        # تحديث عدد المشاهدات
        cursor.execute('''
            UPDATE shared_cards 
            SET views = views + 1
            WHERE id = %s
        ''', (share['id'],))
        
        # إذا كان single_use، وسمه كمستخدم
        if share['is_single_use']:
            cursor.execute('''
                UPDATE shared_cards 
                SET used = TRUE
                WHERE id = %s
            ''', (share['id'],))
        
        conn.commit()
        conn.close()
        
        # حساب مستوى العضوية
        points = share['points']
        if points >= 10000:
            level_name = 'ماسي'
        elif points >= 5000:
            level_name = 'بلاتيني'
        elif points >= 2000:
            level_name = 'ذهبي'
        elif points >= 500:
            level_name = 'فضي'
        else:
            level_name = 'نحاسي'
        
        return jsonify({
            'success': True,
            'member_id': share['member_id'],
            'full_name': share['full_name'],
            'points': share['points'],
            'level': level_name,
            'member_since': share['created_at'].isoformat() if share['created_at'] else None,
            'requires_password': share['password_hash'] is not None
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب البطاقة المشتركة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/shared-card/verify', methods=['POST'])
def verify_shared_card_password():
    """التحقق من كلمة سر البطاقة المشتركة"""
    try:
        data = request.json
        token = data.get('token')
        password = data.get('password')
        
        if not token or not password:
            return jsonify({'success': False, 'error': 'بيانات غير مكتملة'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب الرابط
        cursor.execute('SELECT password_hash FROM shared_cards WHERE token = %s', (token,))
        share = cursor.fetchone()
        
        if not share or not share['password_hash']:
            conn.close()
            return jsonify({'success': False, 'error': 'رابط غير صالح'}), 404
        
        # التحقق من كلمة السر
        if bcrypt.checkpw(password.encode('utf-8'), share['password_hash'].encode('utf-8')):
            conn.close()
            return jsonify({'success': True, 'message': 'تم التحقق بنجاح'})
        else:
            conn.close()
            return jsonify({'success': False, 'error': 'كلمة السر خاطئة'}), 401
        
    except Exception as e:
        print(f"❌ خطأ في التحقق من كلمة السر: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ==================== TRANSFER ENDPOINTS ====================

@app.route('/transfer')
def transfer_page():
    """صفحة تحويل النقاط"""
    return render_template('transfer.html')


@app.route('/api/verify-recipient', methods=['POST'])
def verify_recipient():
    """التحقق من بيانات المستقبل"""
    try:
        data = request.json
        identifier = data.get('identifier', '').strip()
        sender_member_id = data.get('sender_member_id', '').strip()  # رقم عضوية المرسل
        
        if not identifier:
            return jsonify({'success': False, 'message': 'الرجاء إدخال معرف المستخدم'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # تجهيز صيغ مختلفة لرقم الجوال للبحث
        phone_variants = [identifier]
        
        # إذا كان رقم جوال
        if identifier.isdigit():
            # إضافة صيغة بدون 0
            if identifier.startswith('0'):
                phone_variants.append(identifier[1:])  # بدون 0
            else:
                phone_variants.append('0' + identifier)  # مع 0
            
            # إضافة صيغة +966
            clean_number = identifier.lstrip('0')
            phone_variants.append('+966' + clean_number)
            phone_variants.append('966' + clean_number)
        
        print(f"🔍 البحث عن: {identifier}")
        print(f"📱 الصيغ المختلفة: {phone_variants}")
        
        # البحث عن المستخدم (رقم العضوية، الإيميل، أو رقم الجوال بكل الصيغ)
        placeholders = ' OR '.join(['phone = %s'] * len(phone_variants))
        query = f'''
            SELECT id, member_id, full_name, email, phone, avatar, created_at, is_verified
            FROM users
            WHERE member_id = %s OR email = %s OR {placeholders}
            LIMIT 1
        '''
        
        params = [identifier, identifier] + phone_variants
        cursor.execute(query, params)
        
        user = cursor.fetchone()
        
        if not user:
            conn.close()
            return jsonify({'success': False, 'message': 'المستخدم غير موجود'}), 404
        
        # 🚫 منع المستخدم من التحويل لنفسه
        if sender_member_id and user['member_id'] == sender_member_id:
            conn.close()
            return jsonify({'success': False, 'message': '❌ لا يمكنك تحويل النقاط لنفسك!'}), 400
        
        # التحقق من حالة الحساب
        if not user['is_verified']:
            conn.close()
            return jsonify({'success': False, 'message': 'حساب المستخدم غير مفعل'}), 400
        
        # فحص نشاط مشبوه
        warning = None
        account_age_days = (datetime.now() - user['created_at']).days
        
        if account_age_days < 7:
            warning = 'تحذير: هذا الحساب جديد (أقل من أسبوع)'
        
        conn.close()
        
        return jsonify({
            'success': True,
            'user': {
                'member_id': user['member_id'],
                'full_name': user['full_name'],
                'email': user['email'],
                'avatar': user['avatar']
            },
            'warning': warning
        })
        
    except Exception as e:
        print(f"❌ خطأ في التحقق من المستقبل: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/verify-password', methods=['POST'])
def verify_password():
    """التحقق من كلمة سر المستخدم"""
    try:
        data = request.json
        email = data.get('email')
        password = data.get('password')
        
        if not email or not password:
            return jsonify({'success': False, 'message': 'البريد الإلكتروني وكلمة السر مطلوبان'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب بيانات المستخدم
        cursor.execute('''
            SELECT id, email, password, full_name
            FROM users
            WHERE email = %s
        ''', (email,))
        
        user = cursor.fetchone()
        conn.close()
        
        if not user:
            return jsonify({'success': False, 'message': 'المستخدم غير موجود'}), 404
        
        # التحقق من كلمة السر
        if bcrypt.checkpw(password.encode('utf-8'), user['password'].encode('utf-8')):
            return jsonify({
                'success': True,
                'message': 'تم التحقق بنجاح'
            })
        else:
            return jsonify({
                'success': False,
                'message': 'كلمة السر غير صحيحة'
            }), 401
        
    except Exception as e:
        print(f"❌ خطأ في التحقق من كلمة السر: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'حدث خطأ في التحقق من كلمة السر'}), 500


@app.route('/api/send-transfer-verification', methods=['POST'])
def send_transfer_verification():
    """إرسال رمز تحقق للتحويلات الكبيرة"""
    try:
        data = request.json
        email = data.get('email')
        amount = data.get('amount', 0)
        recipient_name = data.get('recipient_name', 'المستخدم')
        
        if not email:
            return jsonify({'success': False, 'message': 'البريد الإلكتروني مطلوب'}), 400
        
        # توليد رمز التحقق
        code = generate_verification_code()
        
        # إنشاء قالب إيميل تأكيد التحويل
        from email_service import send_transfer_verification_email
        
        try:
            send_transfer_verification_email(
                email=email,
                code=code,
                amount=amount,
                recipient_name=recipient_name
            )
            print(f"✅ تم إرسال رمز تحقق التحويل إلى: {email}")
        except Exception as email_error:
            print(f"⚠️ خطأ في إرسال الإيميل: {email_error}")
            # نستمر حتى لو فشل الإيميل
        
        return jsonify({
            'success': True,
            'token': code,  # سنستخدمه للتحقق لاحقاً
            'message': 'تم إرسال رمز التحقق'
        })
        
    except Exception as e:
        print(f"❌ خطأ في إرسال رمز التحقق: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/verify-transfer-code', methods=['POST'])
def verify_transfer_code():
    """التحقق من رمز التحويل"""
    try:
        data = request.json
        token = data.get('token')
        code = data.get('code')
        
        if not token or not code:
            return jsonify({'success': False, 'message': 'الرمز والتوكن مطلوبان'}), 400
        
        # التحقق من الرمز (في هذا التطبيق البسيط، نقارن مباشرة)
        # في الإنتاج، يجب حفظ الرمز في قاعدة البيانات مع وقت انتهاء الصلاحية
        if token == code:
            return jsonify({
                'success': True,
                'message': 'تم التحقق بنجاح'
            })
        else:
            return jsonify({
                'success': False,
                'message': 'رمز التحقق غير صحيح'
            }), 401
        
    except Exception as e:
        print(f"❌ خطأ في التحقق من رمز التحويل: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/transfer-points', methods=['POST'])
def transfer_points():
    """تحويل النقاط بين المستخدمين"""
    try:
        data = request.json
        sender_email = data.get('sender_email')
        recipient_id = data.get('recipient_id')
        amount = data.get('amount')
        reason = data.get('reason', 'تحويل نقاط')
        verification_token = data.get('verification_token')
        
        if not all([sender_email, recipient_id, amount]):
            return jsonify({'success': False, 'message': 'بيانات غير مكتملة'}), 400
        
        if amount < 1:
            return jsonify({'success': False, 'message': 'المبلغ غير صحيح'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب بيانات المرسل
        cursor.execute('''
            SELECT id, member_id, full_name, email, points
            FROM users
            WHERE email = %s
        ''', (sender_email,))
        
        sender = cursor.fetchone()
        
        if not sender:
            conn.close()
            return jsonify({'success': False, 'message': 'المرسل غير موجود'}), 404
        
        # للمبالغ فوق 1000، يجب التحقق من verification_token
        if amount > 1000 and not verification_token:
            conn.close()
            return jsonify({'success': False, 'message': 'يجب التحقق من كلمة السر للمبالغ الكبيرة'}), 400
        
        # التحقق من الرصيد
        if sender['points'] < amount:
            conn.close()
            return jsonify({'success': False, 'message': 'رصيدك غير كافٍ'}), 400
        
        # جلب بيانات المستقبل
        cursor.execute('''
            SELECT id, member_id, full_name, email
            FROM users
            WHERE member_id = %s
        ''', (recipient_id,))
        
        recipient = cursor.fetchone()
        
        if not recipient:
            conn.close()
            return jsonify({'success': False, 'message': 'المستقبل غير موجود'}), 404
        
        # توليد رقم العملية
        transaction_id = f'TRF-{secrets.token_hex(8).upper()}'
        
        # خصم النقاط من المرسل
        cursor.execute('''
            UPDATE users
            SET points = points - %s
            WHERE id = %s
        ''', (amount, sender['id']))
        
        # إضافة النقاط للمستقبل
        cursor.execute('''
            UPDATE users
            SET points = points + %s
            WHERE id = %s
        ''', (amount, recipient['id']))
        
        # تسجيل العملية
        cursor.execute('''
            INSERT INTO point_transfers 
            (transaction_id, sender_email, recipient_email, amount, reason, status, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id, transaction_id
        ''', (
            transaction_id,
            sender['email'],
            recipient['email'],
            amount,
            reason,
            'completed',
            datetime.now()
        ))
        
        result = cursor.fetchone()
        transfer_id = result['id']
        
        # إنشاء رقم الفاتورة
        invoice_number = f'INV-{datetime.now().strftime("%Y%m%d")}-{secrets.token_hex(4).upper()}'
        
        # حفظ الفاتورة في قاعدة البيانات
        invoice_data = {
            'invoice_number': invoice_number,
            'transfer_id': transfer_id,
            'sender': {
                'name': sender['full_name'],
                'email': sender['email'],
                'member_id': sender['member_id']
            },
            'recipient': {
                'name': recipient['full_name'],
                'email': recipient['email'],
                'member_id': recipient['member_id']
            },
            'amount': amount,
            'reason': reason,
            'date': datetime.now().isoformat(),
            'status': 'completed'
        }
        
        cursor.execute('''
            INSERT INTO transfer_invoices 
            (invoice_number, transfer_id, sender_email, recipient_email, 
             sender_name, recipient_name, amount, reason, status, invoice_data, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (
            invoice_number,
            transfer_id,
            sender['email'],
            recipient['email'],
            sender['full_name'],
            recipient['full_name'],
            amount,
            reason,
            'completed',
            json.dumps(invoice_data),
            datetime.now()
        ))
        
        # إرسال إشعارات للطرفين
        try:
            send_transfer_notification(
                sender_id=sender['id'],  # استخدام user id وليس member_id
                sender_email=sender['email'],
                sender_name=sender['full_name'],
                recipient_id=recipient['id'],  # استخدام user id وليس member_id
                recipient_email=recipient['email'], 
                recipient_name=recipient['full_name'],
                amount=amount,
                transaction_id=transaction_id
            )
        except Exception as e:
            print(f"⚠️ لم يتم إرسال الإشعارات: {e}")
        
        conn.commit()
        conn.close()
        
        print(f"✅ تم تحويل {amount} نقطة من {sender['member_id']} إلى {recipient['member_id']}")
        print(f"📄 تم إنشاء فاتورة رقم: {invoice_number}")
        
        return jsonify({
            'success': True,
            'message': 'تم التحويل بنجاح',
            'transaction': {
                'transaction_id': transaction_id,
                'invoice_number': invoice_number,
                'sender_id': sender['member_id'],
                'sender_name': sender['full_name'],
                'recipient_id': recipient['member_id'],
                'recipient_name': recipient['full_name'],
                'amount': amount,
                'reason': reason,
                'timestamp': datetime.now().isoformat(),
                'status': 'completed'
            },
            'invoice': invoice_data
        })
        
    except Exception as e:
        print(f"❌ خطأ في تحويل النقاط: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/user-transfers', methods=['GET'])
def get_user_transfers():
    """جلب تحويلات المستخدم"""
    try:
        member_id = request.args.get('member_id')
        limit = int(request.args.get('limit', 10))
        
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        cursor.execute('''
            SELECT 
                pt.*,
                us.full_name as sender_name,
                us.member_id as sender_member_id,
                ur.full_name as recipient_name,
                ur.member_id as recipient_member_id
            FROM point_transfers pt
            JOIN users us ON pt.sender_email = us.email
            JOIN users ur ON pt.recipient_email = ur.email
            WHERE us.member_id = %s OR ur.member_id = %s
            ORDER BY pt.created_at DESC
            LIMIT %s
        ''', (member_id, member_id, limit))
        
        transfers = cursor.fetchall()
        conn.close()
        
        # تحويل datetime إلى string
        for transfer in transfers:
            if transfer.get('created_at'):
                transfer['created_at'] = transfer['created_at'].isoformat()
            if transfer.get('dispute_request_time'):
                transfer['dispute_request_time'] = transfer['dispute_request_time'].isoformat()
        
        return jsonify({
            'success': True,
            'transfers': transfers
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب التحويلات: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/user-favorites', methods=['GET'])
def get_user_favorites():
    """جلب قائمة المفضلة"""
    try:
        member_id = request.args.get('member_id')
        
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب المستخدمين الذين تم التحويل لهم أكثر من مرة
        cursor.execute('''
            SELECT 
                u.member_id,
                u.full_name,
                u.avatar,
                COUNT(*) as transfer_count
            FROM point_transfers pt
            JOIN users u ON pt.recipient_email = u.email
            WHERE pt.sender_email = (SELECT email FROM users WHERE member_id = %s) AND pt.status = 'completed'
            GROUP BY u.member_id, u.full_name, u.avatar
            HAVING COUNT(*) >= 2
            ORDER BY transfer_count DESC
            LIMIT 8
        ''', (member_id,))
        
        favorites = cursor.fetchall()
        conn.close()
        
        return jsonify({
            'success': True,
            'favorites': favorites
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب المفضلة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/transfer-invoice/<invoice_number>', methods=['GET'])
def get_transfer_invoice(invoice_number):
    """جلب فاتورة تحويل محددة"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        cursor.execute('''
            SELECT * FROM transfer_invoices
            WHERE invoice_number = %s
        ''', (invoice_number,))
        
        invoice = cursor.fetchone()
        
        if not invoice:
            conn.close()
            return jsonify({'success': False, 'message': 'الفاتورة غير موجودة'}), 404
        
        # تحديث عدد مرات التحميل
        cursor.execute('''
            UPDATE transfer_invoices
            SET download_count = download_count + 1,
                last_downloaded_at = %s
            WHERE invoice_number = %s
        ''', (datetime.now(), invoice_number))
        
        conn.commit()
        conn.close()
        
        # تحويل datetime إلى string
        if invoice.get('created_at'):
            invoice['created_at'] = invoice['created_at'].isoformat()
        if invoice.get('last_downloaded_at'):
            invoice['last_downloaded_at'] = invoice['last_downloaded_at'].isoformat()
        
        return jsonify({
            'success': True,
            'invoice': invoice
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب الفاتورة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/user-invoices', methods=['GET'])
def get_user_invoices():
    """جلب جميع فواتير المستخدم"""
    try:
        email = request.args.get('email')
        limit = int(request.args.get('limit', 20))
        
        if not email:
            return jsonify({'success': False, 'message': 'البريد الإلكتروني مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        cursor.execute('''
            SELECT * FROM transfer_invoices
            WHERE sender_email = %s OR recipient_email = %s
            ORDER BY created_at DESC
            LIMIT %s
        ''', (email, email, limit))
        
        invoices = cursor.fetchall()
        conn.close()
        
        # تحويل datetime إلى string
        for invoice in invoices:
            if invoice.get('created_at'):
                invoice['created_at'] = invoice['created_at'].isoformat()
            if invoice.get('last_downloaded_at'):
                invoice['last_downloaded_at'] = invoice['last_downloaded_at'].isoformat()
        
        return jsonify({
            'success': True,
            'invoices': invoices
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب الفواتير: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/monthly-transfer-summary', methods=['GET'])
def get_monthly_summary():
    """جلب ملخص التحويلات الشهرية"""
    try:
        member_id = request.args.get('member_id')
        
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # حساب أول يوم من الشهر الحالي
        today = datetime.now()
        first_day = today.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        
        cursor.execute('''
            SELECT 
                COUNT(*) as transfer_count,
                COALESCE(SUM(amount), 0) as total_amount
            FROM point_transfers
            WHERE sender_email = (SELECT email FROM users WHERE member_id = %s) 
            AND status = 'completed'
            AND created_at >= %s
        ''', (member_id, first_day))
        
        summary = cursor.fetchone()
        conn.close()
        
        return jsonify({
            'success': True,
            'count': summary['transfer_count'],
            'total': summary['total_amount']
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب الملخص: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/dispute-transfer', methods=['POST'])
def dispute_transfer():
    """طلب استرجاع تحويل"""
    try:
        data = request.json
        transaction_id = data.get('transaction_id')
        member_id = data.get('member_id')
        reason = data.get('reason')
        
        if not all([transaction_id, member_id, reason]):
            return jsonify({'success': False, 'message': 'بيانات غير مكتملة'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب العملية
        cursor.execute('''
            SELECT * FROM point_transfers
            WHERE transaction_id = %s AND sender_id = %s
        ''', (transaction_id, member_id))
        
        transfer = cursor.fetchone()
        
        if not transfer:
            conn.close()
            return jsonify({'success': False, 'message': 'العملية غير موجودة'}), 404
        
        # التحقق من الشروط
        if transfer['is_disputed']:
            conn.close()
            return jsonify({'success': False, 'message': 'تم طلب الاسترجاع مسبقاً'}), 400
        
        if transfer['status'] != 'completed':
            conn.close()
            return jsonify({'success': False, 'message': 'لا يمكن استرجاع هذه العملية'}), 400
        
        # التحقق من المدة (15 دقيقة)
        time_diff = datetime.now() - transfer['timestamp']
        if time_diff.total_seconds() > 15 * 60:
            conn.close()
            return jsonify({'success': False, 'message': 'انتهت مدة طلب الاسترجاع (15 دقيقة)'}), 400
        
        # تحديث حالة العملية
        cursor.execute('''
            UPDATE point_transfers
            SET is_disputed = TRUE,
                dispute_status = 'pending',
                dispute_request_time = %s,
                dispute_reason = %s
            WHERE transaction_id = %s
        ''', (datetime.now(), reason, transaction_id))
        
        # إرسال إشعار للطرفين
        cursor.execute('''
            SELECT id, email FROM users WHERE member_id = %s OR member_id = %s
        ''', (transfer.get('sender_member_id'), transfer.get('recipient_member_id')))
        
        users = cursor.fetchall()
        
        for user in users:
            cursor.execute('''
                INSERT INTO notifications (user_id, user_email, type, title, message, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
            ''', (
                user['id'],
                user['email'],
                'dispute_request',
                '⚠️ طلب استرجاع تحويل',
                f'تم طلب استرجاع التحويل رقم {transaction_id}',
                datetime.now()
            ))
        
        conn.commit()
        conn.close()
        
        print(f"✅ تم تقديم طلب استرجاع للعملية {transaction_id}")
        
        return jsonify({
            'success': True,
            'message': 'تم تقديم طلب الاسترجاع بنجاح',
            'dispute_status': 'pending'
        })
        
    except Exception as e:
        print(f"❌ خطأ في طلب الاسترجاع: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ========================================
# 🎯 APIs للمميزات المتقدمة للتحويلات
# ========================================

# 1. إدارة المفضلة (Favorites)
@app.route('/api/favorites', methods=['GET'])
def get_favorites():
    """الحصول على قائمة المفضلة - محسن للسرعة"""
    try:
        member_id = request.args.get('member_id')
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # استعلام محسن - دمج كل شيء في استعلام واحد
        cursor.execute('''
            SELECT 
                f.id,
                f.nickname,
                f.created_at,
                u.full_name as name, 
                u.avatar as profile_picture, 
                u.member_id as favorite_member_id
            FROM transfer_favorites f
            JOIN users u ON f.favorite_email = u.email
            WHERE f.user_email = (
                SELECT email FROM users WHERE member_id = %s LIMIT 1
            )
            ORDER BY f.created_at DESC
            LIMIT 100
        ''', (member_id,))
        
        favorites = cursor.fetchall()
        conn.close()
        
        return jsonify({
            'success': True,
            'favorites': [dict(f) for f in favorites]
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب المفضلة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/favorites', methods=['POST'])
def add_favorite():
    """إضافة مستخدم للمفضلة"""
    try:
        data = request.json
        member_id = data.get('member_id')
        favorite_member_id = data.get('favorite_member_id')
        nickname = data.get('nickname', '')
        
        if not all([member_id, favorite_member_id]):
            return jsonify({'success': False, 'message': 'بيانات غير مكتملة'}), 400
        
        if member_id == favorite_member_id:
            return jsonify({'success': False, 'message': 'لا يمكن إضافة نفسك للمفضلة'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # الحصول على emails من member_ids
        cursor.execute('SELECT email FROM users WHERE member_id = %s', (member_id,))
        user = cursor.fetchone()
        cursor.execute('SELECT email FROM users WHERE member_id = %s', (favorite_member_id,))
        favorite = cursor.fetchone()
        
        if not user or not favorite:
            conn.close()
            return jsonify({'success': False, 'message': 'المستخدم غير موجود'}), 404
        
        user_email = user['email']
        favorite_email = favorite['email']
        
        # التحقق من عدم التكرار
        cursor.execute('''
            SELECT id FROM transfer_favorites
            WHERE user_email = %s AND favorite_email = %s
        ''', (user_email, favorite_email))
        
        if cursor.fetchone():
            conn.close()
            return jsonify({'success': False, 'message': 'المستخدم موجود في المفضلة بالفعل'}), 400
        
        # إضافة للمفضلة
        cursor.execute('''
            INSERT INTO transfer_favorites (user_email, favorite_email, nickname)
            VALUES (%s, %s, %s)
            RETURNING id
        ''', (user_email, favorite_email, nickname))
        
        favorite_id = cursor.fetchone()['id']
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تمت الإضافة للمفضلة بنجاح',
            'favorite_id': favorite_id
        })
        
    except Exception as e:
        print(f"❌ خطأ في إضافة المفضلة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/favorites/<int:favorite_id>', methods=['PUT'])
def update_favorite_nickname(favorite_id):
    """تحديث اللقب في المفضلة"""
    try:
        data = request.json
        nickname = data.get('nickname', '')
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE transfer_favorites
            SET nickname = %s
            WHERE id = %s
        ''', (nickname, favorite_id))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم تحديث اللقب بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في تحديث اللقب: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/favorites/<int:favorite_id>', methods=['DELETE'])
def remove_favorite(favorite_id):
    """حذف من المفضلة"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM transfer_favorites WHERE id = %s', (favorite_id,))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم الحذف من المفضلة بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في حذف المفضلة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# 2. سجل التحويلات مع التصفية (Transfer History)
@app.route('/api/transfers/history', methods=['GET'])
def get_transfer_history():
    """الحصول على سجل التحويلات مع التصفية"""
    try:
        member_id = request.args.get('member_id')
        filter_type = request.args.get('type', 'all')  # all, sent, received
        start_date = request.args.get('start_date')
        end_date = request.args.get('end_date')
        limit = int(request.args.get('limit', 50))
        offset = int(request.args.get('offset', 0))
        
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # بناء الاستعلام
        where_conditions = []
        params = []
        
        if filter_type == 'sent':
            where_conditions.append('sender_member_id = %s')
            params.append(member_id)
        elif filter_type == 'received':
            where_conditions.append('recipient_member_id = %s')
            params.append(member_id)
        else:
            where_conditions.append('(sender_member_id = %s OR recipient_member_id = %s)')
            params.extend([member_id, member_id])
        
        if start_date:
            where_conditions.append('created_at >= %s')
            params.append(start_date)
        
        if end_date:
            where_conditions.append('created_at <= %s')
            params.append(end_date)
        
        where_clause = ' AND '.join(where_conditions)
        
        # الحصول على البيانات بشكل محسن (تجنب COUNT للسرعة)
        params.extend([limit, offset])
        cursor.execute(f'''
            SELECT 
                t.id,
                t.transaction_id,
                t.sender_member_id,
                t.recipient_member_id,
                t.amount,
                t.reason as note,
                t.status,
                t.created_at,
                u1.full_name as sender_name,
                u1.avatar as sender_picture,
                u2.full_name as recipient_name,
                u2.avatar as recipient_picture
            FROM point_transfers t
            LEFT JOIN users u1 ON t.sender_member_id = u1.member_id
            LEFT JOIN users u2 ON t.recipient_member_id = u2.member_id
            WHERE {where_clause}
            ORDER BY t.created_at DESC
            LIMIT %s OFFSET %s
        ''', params)
        
        transfers = cursor.fetchall()
        
        # حساب العدد الكلي فقط عند الحاجة (للصفحة الأولى)
        total_count = len(transfers) + offset
        if offset == 0 and len(transfers) == limit:
            cursor.execute(f'SELECT COUNT(*) as total FROM point_transfers WHERE {where_clause}', params[:-2])
            total_count = cursor.fetchone()['total']
        conn.close()
        
        return jsonify({
            'success': True,
            'transfers': [dict(t) for t in transfers],
            'total': total_count,
            'limit': limit,
            'offset': offset
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب السجل: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# 3. طلبات التحويل (Transfer Requests)
@app.route('/api/transfer-requests', methods=['POST'])
def create_transfer_request():
    """إنشاء طلب تحويل"""
    try:
        data = request.json
        requester_id = data.get('requester_id')
        target_member_id = data.get('target_member_id')
        amount = data.get('amount')
        message = data.get('message', '')
        
        if not all([requester_id, target_member_id, amount]):
            return jsonify({'success': False, 'message': 'بيانات غير مكتملة'}), 400
        
        if amount <= 0:
            return jsonify({'success': False, 'message': 'المبلغ يجب أن يكون أكبر من صفر'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # التحقق من عدم وجود طلب مفتوح
        cursor.execute('''
            SELECT id FROM transfer_requests
            WHERE requester_id = %s AND target_member_id = %s AND status = 'pending'
        ''', (requester_id, target_member_id))
        
        if cursor.fetchone():
            conn.close()
            return jsonify({'success': False, 'message': 'لديك طلب مفتوح بالفعل مع هذا المستخدم'}), 400
        
        # إنشاء الطلب
        cursor.execute('''
            INSERT INTO transfer_requests 
            (requester_id, target_member_id, amount, message, expires_at)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id
        ''', (requester_id, target_member_id, amount, message, datetime.now() + timedelta(hours=24)))
        
        request_id = cursor.fetchone()['id']
        
        # جلب بيانات المستخدمين للإشعارات
        cursor.execute('''
            SELECT id, member_id, email, full_name FROM users WHERE member_id IN (%s, %s)
        ''', (requester_id, target_member_id))
        
        users_data = cursor.fetchall()
        requester_data = next((u for u in users_data if u['member_id'] == requester_id), None)
        target_data = next((u for u in users_data if u['member_id'] == target_member_id), None)
        
        # إرسال إشعار بالطلب الجديد
        if requester_data and target_data:
            try:
                send_request_notification(
                    requester_id=requester_data['id'],  # استخدام user id
                    requester_email=requester_data['email'],
                    requester_name=requester_data['full_name'],
                    target_id=target_data['id'],  # استخدام user id
                    target_email=target_data['email'],
                    target_name=target_data['full_name'],
                    amount=amount,
                    request_id=request_id,
                    status='received'
                )
            except Exception as e:
                print(f"⚠️ لم يتم إرسال إشعار الطلب: {e}")
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم إرسال الطلب بنجاح',
            'request_id': request_id
        })
        
    except Exception as e:
        print(f"❌ خطأ في إنشاء طلب التحويل: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/transfer-requests', methods=['GET'])
def get_transfer_requests():
    """الحصول على طلبات التحويل - محسن للسرعة مع فلترة"""
    try:
        member_id = request.args.get('member_id')
        request_type = request.args.get('type', 'received')  # received, sent
        status_filter = request.args.get('status', 'all')  # all, pending, accepted, rejected, expired
        
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # بناء شرط الفلترة
        status_condition = ""
        if status_filter != 'all':
            status_condition = f"AND r.status = '{status_filter}'"
        
        if request_type == 'sent':
            cursor.execute(f'''
                SELECT 
                    r.id,
                    r.requester_id,
                    r.target_member_id,
                    r.amount,
                    r.message,
                    r.status,
                    r.created_at,
                    r.expires_at,
                    u.full_name as target_name,
                    u.avatar as target_picture
                FROM transfer_requests r
                INNER JOIN users u ON r.target_member_id = u.member_id
                WHERE r.requester_id = %s {status_condition}
                ORDER BY r.created_at DESC
                LIMIT 100
            ''', (member_id,))
        else:
            cursor.execute(f'''
            SELECT 
                r.id,
                r.requester_id,
                r.target_member_id,
                r.amount,
                r.message,
                r.status,
                r.created_at,
                r.expires_at,
                u.full_name as requester_name,
                u.avatar as requester_picture
            FROM transfer_requests r
            INNER JOIN users u ON r.requester_id = u.member_id
            WHERE r.target_member_id = %s {status_condition}
            ORDER BY r.created_at DESC
            LIMIT 100
        ''', (member_id,))
        
        requests_list = cursor.fetchall()
        conn.close()
        
        return jsonify({
            'success': True,
            'requests': [dict(r) for r in requests_list]
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب الطلبات: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/transfer-requests/<int:request_id>/accept', methods=['POST'])
def accept_transfer_request(request_id):
    """قبول طلب التحويل"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب الطلب
        cursor.execute('''
            SELECT * FROM transfer_requests WHERE id = %s AND status = 'pending'
        ''', (request_id,))
        
        req = cursor.fetchone()
        if not req:
            conn.close()
            return jsonify({'success': False, 'message': 'الطلب غير موجود أو تم معالجته'}), 404
        
        # التحقق من انتهاء الصلاحية
        if datetime.now() > req['expires_at']:
            cursor.execute('''
                UPDATE transfer_requests SET status = 'expired' WHERE id = %s
            ''', (request_id,))
            conn.commit()
            conn.close()
            return jsonify({'success': False, 'message': 'انتهت صلاحية الطلب'}), 400
        
        # التحقق من الرصيد
        cursor.execute('''
            SELECT id, email, full_name, points FROM users WHERE member_id = %s
        ''', (req['target_member_id'],))
        
        user = cursor.fetchone()
        if not user or user['points'] < req['amount']:
            conn.close()
            return jsonify({'success': False, 'message': 'رصيد غير كافٍ'}), 400
        
        # إجراء التحويل
        transaction_id = f"REQ-{secrets.token_hex(8).upper()}"
        
        # جلب بيانات المستلم (الطالب)
        cursor.execute('SELECT id, email, full_name FROM users WHERE member_id = %s', (req['requester_id'],))
        recipient = cursor.fetchone()
        
        cursor.execute('''
            INSERT INTO point_transfers 
            (transaction_id, sender_email, recipient_email, sender_member_id, recipient_member_id, amount, reason, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ''', (transaction_id, sender['email'], recipient['email'], req['target_member_id'], req['requester_id'], 
              req['amount'], f"تحويل بناءً على طلب - {req['message']}", 'completed'))
        
        # تحديث الأرصدة
        cursor.execute('''
            UPDATE users SET points = points - %s WHERE member_id = %s
        ''', (req['amount'], req['target_member_id']))
        
        cursor.execute('''
            UPDATE users SET points = points + %s WHERE member_id = %s
        ''', (req['amount'], req['requester_id']))
        
        # تحديث الطلب
        try:
            # محاولة تحديث مع transaction_id
            cursor.execute('''
                UPDATE transfer_requests 
                SET status = 'accepted', 
                    responded_at = %s,
                    transaction_id = %s
                WHERE id = %s
            ''', (datetime.now(), transaction_id, request_id))
        except Exception as update_error:
            # إذا فشل (ربما العمود transaction_id غير موجود)، جرب بدونه
            print(f"⚠️ فشل تحديث بـ transaction_id: {update_error}")
            cursor.execute('''
                UPDATE transfer_requests 
                SET status = 'accepted', 
                    responded_at = %s
                WHERE id = %s
            ''', (datetime.now(), request_id))
            print("✅ تم التحديث بدون transaction_id")
        
        # إرسال إشعارات بقبول الطلب
        try:
            send_request_notification(
                requester_id=recipient['id'],  # user id للطالب
                requester_email=recipient['email'],
                requester_name=recipient['full_name'],
                target_id=user['id'],  # user id للمستهدف
                target_email=user['email'],
                target_name=user['full_name'],
                amount=req['amount'],
                request_id=request_id,
                status='accepted'
            )
        except Exception as e:
            print(f"⚠️ لم يتم إرسال إشعار القبول: {e}")
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم قبول الطلب وإتمام التحويل',
            'transaction_id': transaction_id
        })
        
    except Exception as e:
        print(f"❌ خطأ في قبول الطلب: {str(e)}")
        print(f"❌ تفاصيل الخطأ: {type(e).__name__}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/transfer-requests/<int:request_id>/reject', methods=['POST'])
def reject_transfer_request(request_id):
    """رفض طلب التحويل"""
    try:
        data = request.json
        reason = data.get('reason', '')
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب الطلب
        cursor.execute('''
            SELECT * FROM transfer_requests WHERE id = %s AND status = 'pending'
        ''', (request_id,))
        
        req = cursor.fetchone()
        if not req:
            conn.close()
            return jsonify({'success': False, 'message': 'الطلب غير موجود أو تم معالجته'}), 404
        
        # تحديث الطلب
        cursor.execute('''
            UPDATE transfer_requests 
            SET status = 'rejected', 
                responded_at = %s,
                rejection_reason = %s
            WHERE id = %s
        ''', (datetime.now(), reason, request_id))
        
        # إرسال إشعار بالرفض
        try:
            # جلب بيانات المستخدمين
            cursor.execute('SELECT id, member_id, email, full_name FROM users WHERE member_id IN (%s, %s)', 
                          (req['requester_id'], req['target_member_id']))
            users = cursor.fetchall()
            
            requester_user = next((u for u in users if u['member_id'] == req['requester_id']), None)
            target_user = next((u for u in users if u['member_id'] == req['target_member_id']), None)
            
            if requester_user and target_user:
                send_request_notification(
                    requester_id=requester_user['id'],  # user id
                    requester_email=requester_user['email'],
                    requester_name=requester_user['full_name'],
                    target_id=target_user['id'],  # user id
                    target_email=target_user['email'],
                    target_name=target_user['full_name'],
                    amount=req['amount'],
                    request_id=request_id,
                    status='rejected'
                )
        except Exception as e:
            print(f"⚠️ لم يتم إرسال إشعار الرفض: {e}")
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم رفض الطلب'
        })
        
    except Exception as e:
        print(f"❌ خطأ في رفض الطلب: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# 4. حدود التحويل (Transfer Limits)
@app.route('/api/limits', methods=['GET'])
def get_transfer_limits():
    """الحصول على حدود التحويل"""
    try:
        member_id = request.args.get('member_id')
        
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        cursor.execute('''
            SELECT * FROM user_transfer_limits WHERE member_id = %s
        ''', (member_id,))
        
        limits = cursor.fetchone()
        
        if not limits:
            # إنشاء حدود افتراضية
            cursor.execute('''
                INSERT INTO user_transfer_limits 
                (member_id, daily_limit, weekly_limit, monthly_limit)
                VALUES (%s, %s, %s, %s)
                RETURNING *
            ''', (member_id, 5000, 20000, 50000))
            
            limits = cursor.fetchone()
            conn.commit()
        
        conn.close()
        
        return jsonify({
            'success': True,
            'limits': dict(limits)
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب الحدود: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/limits', methods=['PUT'])
def update_transfer_limits():
    """تحديث حدود التحويل"""
    try:
        data = request.json
        member_id = data.get('member_id')
        daily_limit = data.get('daily_limit')
        weekly_limit = data.get('weekly_limit')
        monthly_limit = data.get('monthly_limit')
        
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor()
        
        update_fields = []
        params = []
        
        if daily_limit is not None:
            update_fields.append('daily_limit = %s')
            params.append(daily_limit)
        
        if weekly_limit is not None:
            update_fields.append('weekly_limit = %s')
            params.append(weekly_limit)
        
        if monthly_limit is not None:
            update_fields.append('monthly_limit = %s')
            params.append(monthly_limit)
        
        if not update_fields:
            return jsonify({'success': False, 'message': 'لا توجد بيانات للتحديث'}), 400
        
        params.append(member_id)
        
        cursor.execute(f'''
            UPDATE user_transfer_limits
            SET {', '.join(update_fields)}
            WHERE member_id = %s
        ''', params)
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم تحديث الحدود بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في تحديث الحدود: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# 5. قائمة الحظر (Blocklist)
@app.route('/api/blocklist', methods=['GET'])
def get_blocklist():
    """الحصول على قائمة الحظر"""
    try:
        member_id = request.args.get('member_id')
        
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        cursor.execute('''
            SELECT 
                b.*,
                u.full_name as blocked_name,
                u.avatar as blocked_picture
            FROM transfer_blocklist b
            JOIN users u ON b.blocked_member_id = u.member_id
            WHERE b.blocker_member_id = %s
            ORDER BY b.created_at DESC
        ''', (member_id,))
        
        blocklist = cursor.fetchall()
        conn.close()
        
        return jsonify({
            'success': True,
            'blocklist': [dict(b) for b in blocklist]
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب قائمة الحظر: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/blocklist', methods=['POST'])
def add_to_blocklist():
    """إضافة مستخدم لقائمة الحظر"""
    try:
        data = request.json
        blocker_id = data.get('blocker_id')
        blocked_id = data.get('blocked_id')
        reason = data.get('reason', '')
        
        if not all([blocker_id, blocked_id]):
            return jsonify({'success': False, 'message': 'بيانات غير مكتملة'}), 400
        
        if blocker_id == blocked_id:
            return jsonify({'success': False, 'message': 'لا يمكن حظر نفسك'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # التحقق من عدم التكرار
        cursor.execute('''
            SELECT id FROM transfer_blocklist
            WHERE blocker_member_id = %s AND blocked_member_id = %s
        ''', (blocker_id, blocked_id))
        
        if cursor.fetchone():
            conn.close()
            return jsonify({'success': False, 'message': 'المستخدم محظور بالفعل'}), 400
        
        # إضافة للحظر
        cursor.execute('''
            INSERT INTO transfer_blocklist (blocker_member_id, blocked_member_id, reason)
            VALUES (%s, %s, %s)
            RETURNING id
        ''', (blocker_id, blocked_id, reason))
        
        block_id = cursor.fetchone()['id']
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم حظر المستخدم بنجاح',
            'block_id': block_id
        })
        
    except Exception as e:
        print(f"❌ خطأ في إضافة للحظر: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/blocklist/<int:block_id>', methods=['DELETE'])
def remove_from_blocklist(block_id):
    """إزالة مستخدم من قائمة الحظر"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM transfer_blocklist WHERE id = %s', (block_id,))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم إلغاء الحظر بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في إلغاء الحظر: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# 6. التقييمات (Ratings)
@app.route('/api/transfers/<transaction_id>/rating', methods=['GET'])
def get_transfer_rating(transaction_id):
    """الحصول على تقييم التحويل الموجود"""
    try:
        member_id = request.args.get('member_id')
        
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # البحث عن التقييم
        cursor.execute('''
            SELECT * FROM transfer_ratings
            WHERE transaction_id = %s AND rater_member_id = %s
        ''', (transaction_id, member_id))
        
        rating = cursor.fetchone()
        conn.close()
        
        if rating:
            return jsonify({
                'success': True,
                'rating': dict(rating)
            })
        else:
            return jsonify({
                'success': False,
                'message': 'لا يوجد تقييم'
            })
        
    except Exception as e:
        print(f"❌ خطأ في جلب التقييم: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/transfers/<transaction_id>/rate', methods=['POST'])
def rate_transfer(transaction_id):
    """تقييم عملية تحويل"""
    try:
        data = request.json
        rater_id = data.get('rater_id')
        rating = data.get('rating')
        comment = data.get('comment', '')
        
        if not all([rater_id, rating]):
            return jsonify({'success': False, 'message': 'بيانات غير مكتملة'}), 400
        
        if rating < 1 or rating > 5:
            return jsonify({'success': False, 'message': 'التقييم يجب أن يكون بين 1 و 5'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب التحويل
        cursor.execute('''
            SELECT id, * FROM point_transfers WHERE transaction_id = %s
        ''', (transaction_id,))
        
        transfer = cursor.fetchone()
        if not transfer:
            conn.close()
            return jsonify({'success': False, 'message': 'التحويل غير موجود'}), 404
        
        transfer_id = transfer['id']  # الحصول على transfer_id الصحيح
        
        # التحقق من أن المقيّم طرف في العملية
        if rater_id not in [transfer.get('sender_member_id'), transfer.get('recipient_member_id')]:
            conn.close()
            return jsonify({'success': False, 'message': 'غير مصرح لك بتقييم هذه العملية'}), 403
        
        # تحديد الطرف الآخر
        rated_member_id = transfer.get('recipient_member_id') if rater_id == transfer.get('sender_member_id') else transfer.get('sender_member_id')
        
        # التحقق من عدم التكرار
        cursor.execute('''
            SELECT id FROM transfer_ratings
            WHERE transfer_id = %s AND rater_member_id = %s
        ''', (transfer_id, rater_id))
        
        if cursor.fetchone():
            conn.close()
            return jsonify({'success': False, 'message': 'تم تقييم هذه العملية مسبقاً'}), 400
        
        # إضافة التقييم
        cursor.execute('''
            INSERT INTO transfer_ratings 
            (transfer_id, transaction_id, rater_member_id, rated_member_id, rating, comment)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id
        ''', (transfer_id, transaction_id, rater_id, rated_member_id, rating, comment))
        
        rating_id = cursor.fetchone()['id']
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم التقييم بنجاح',
            'rating_id': rating_id
        })
        
    except Exception as e:
        print(f"❌ خطأ في التقييم: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/users/<member_id>/ratings', methods=['GET'])
def get_user_ratings(member_id):
    """الحصول على تقييمات المستخدم"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # الحصول على التقييمات
        cursor.execute('''
            SELECT 
                r.*,
                u.name as rater_name,
                u.profile_picture as rater_picture
            FROM transfer_ratings r
            JOIN users u ON r.rater_member_id = u.member_id
            WHERE r.rated_member_id = %s
            ORDER BY r.created_at DESC
            LIMIT 50
        ''', (member_id,))
        
        ratings = cursor.fetchall()
        
        # حساب المتوسط
        cursor.execute('''
            SELECT 
                AVG(rating) as average_rating,
                COUNT(*) as total_ratings
            FROM transfer_ratings
            WHERE rated_member_id = %s
        ''', (member_id,))
        
        stats = cursor.fetchone()
        conn.close()
        
        return jsonify({
            'success': True,
            'ratings': [dict(r) for r in ratings],
            'average_rating': float(stats['average_rating']) if stats['average_rating'] else 0,
            'total_ratings': stats['total_ratings']
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب التقييمات: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# 7. روابط التحويل (Transfer Links)
@app.route('/api/transfer-links', methods=['POST'])
def create_transfer_link():
    """إنشاء رابط تحويل"""
    try:
        data = request.json
        creator_id = data.get('creator_id')
        amount = data.get('amount')
        max_uses = data.get('max_uses', 1)
        expires_hours = data.get('expires_hours', 24)
        note = data.get('note', '')
        
        if not all([creator_id, amount]):
            return jsonify({'success': False, 'message': 'بيانات غير مكتملة'}), 400
        
        if amount <= 0:
            return jsonify({'success': False, 'message': 'المبلغ يجب أن يكون أكبر من صفر'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # التحقق من الرصيد (المبلغ × عدد الاستخدامات)
        total_needed = amount * max_uses
        cursor.execute('''
            SELECT points FROM users WHERE member_id = %s
        ''', (creator_id,))
        
        user = cursor.fetchone()
        if not user or user['points'] < total_needed:
            conn.close()
            return jsonify({
                'success': False, 
                'message': f'رصيد غير كافٍ. تحتاج {total_needed} نقطة'
            }), 400
        
        # إنشاء الرابط
        link_code = secrets.token_urlsafe(12)  # 16 حرفاً base64
        expires_at = datetime.now() + timedelta(hours=expires_hours)
        
        cursor.execute('''
            INSERT INTO transfer_links 
            (creator_member_id, link_code, amount, max_uses, expires_at, description)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id, link_code
        ''', (creator_id, link_code, amount, max_uses, expires_at, note))
        
        link = cursor.fetchone()
        conn.commit()
        conn.close()
        
        # إنشاء الرابط الكامل
        base_url = request.host_url.rstrip('/')
        full_link = f"{base_url}/transfer-link/{link['link_code']}"
        
        return jsonify({
            'success': True,
            'message': 'تم إنشاء الرابط بنجاح',
            'link_id': link['id'],
            'link_code': link['link_code'],
            'full_link': full_link,
            'expires_at': expires_at.isoformat()
        })
        
    except Exception as e:
        print(f"❌ خطأ في إنشاء الرابط: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/transfer-links/<link_code>', methods=['GET'])
def get_transfer_link(link_code):
    """الحصول على معلومات رابط التحويل"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        cursor.execute('''
            SELECT 
                l.*,
                u.name as creator_name,
                u.profile_picture as creator_picture
            FROM transfer_links l
            JOIN users u ON l.creator_member_id = u.member_id
            WHERE l.link_code = %s
        ''', (link_code,))
        
        link = cursor.fetchone()
        
        if not link:
            conn.close()
            return jsonify({'success': False, 'message': 'الرابط غير موجود'}), 404
        
        # التحقق من الصلاحية
        is_valid = (
            link['is_active'] and
            datetime.now() < link['expires_at'] and
            link['current_uses'] < link['max_uses']
        )
        
        conn.close()
        
        link_dict = dict(link)
        link_dict['is_valid'] = is_valid
        
        return jsonify({
            'success': True,
            'link': link_dict
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب الرابط: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/transfer-links/<link_code>/use', methods=['POST'])
def use_transfer_link(link_code):
    """استخدام رابط التحويل"""
    try:
        data = request.json
        recipient_id = data.get('recipient_id')
        
        if not recipient_id:
            return jsonify({'success': False, 'message': 'معرف المستلم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب الرابط
        cursor.execute('''
            SELECT * FROM transfer_links WHERE link_code = %s
        ''', (link_code,))
        
        link = cursor.fetchone()
        
        if not link:
            conn.close()
            return jsonify({'success': False, 'message': 'الرابط غير موجود'}), 404
        
        # التحقق من الصلاحية
        if not link['is_active']:
            conn.close()
            return jsonify({'success': False, 'message': 'الرابط غير نشط'}), 400
        
        if datetime.now() >= link['expires_at']:
            conn.close()
            return jsonify({'success': False, 'message': 'انتهت صلاحية الرابط'}), 400
        
        if link['current_uses'] >= link['max_uses']:
            conn.close()
            return jsonify({'success': False, 'message': 'تم استنفاذ عدد الاستخدامات'}), 400
        
        # التحقق من عدم الاستخدام المسبق
        cursor.execute('''
            SELECT id FROM transfer_link_usage
            WHERE link_id = %s AND recipient_member_id = %s
        ''', (link['id'], recipient_id))
        
        if cursor.fetchone():
            conn.close()
            return jsonify({'success': False, 'message': 'لقد استخدمت هذا الرابط مسبقاً'}), 400
        
        # التحقق من الرصيد
        cursor.execute('''
            SELECT points FROM users WHERE member_id = %s
        ''', (link['creator_member_id'],))
        
        creator = cursor.fetchone()
        if not creator or creator['points'] < link['amount']:
            conn.close()
            return jsonify({'success': False, 'message': 'رصيد المُنشئ غير كافٍ'}), 400
        
        # إجراء التحويل
        transaction_id = f"LINK-{secrets.token_hex(8).upper()}"
        
        # جلب بيانات المرسل والمستقبل
        cursor.execute('SELECT email FROM users WHERE member_id = %s', (link['creator_member_id'],))
        sender = cursor.fetchone()
        cursor.execute('SELECT email FROM users WHERE member_id = %s', (recipient_id,))
        recipient = cursor.fetchone()
        
        cursor.execute('''
            INSERT INTO point_transfers 
            (transaction_id, sender_email, recipient_email, sender_member_id, recipient_member_id, amount, reason, status, link_code)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (transaction_id, sender['email'], recipient['email'], link['creator_member_id'], recipient_id, 
              link['amount'], f"تحويل عبر رابط - {link.get('description', 'بدون وصف')}", 'completed', link_code))
        
        # تحديث الأرصدة
        cursor.execute('''
            UPDATE users SET points = points - %s WHERE member_id = %s
        ''', (link['amount'], link['creator_member_id']))
        
        cursor.execute('''
            UPDATE users SET points = points + %s WHERE member_id = %s
        ''', (link['amount'], recipient_id))
        
        # تسجيل الاستخدام
        cursor.execute('''
            INSERT INTO transfer_link_usage 
            (link_id, recipient_member_id, transaction_id)
            VALUES (%s, %s, %s)
        ''', (link['id'], recipient_id, transaction_id))
        
        # تحديث عداد الاستخدام
        cursor.execute('''
            UPDATE transfer_links 
            SET current_uses = current_uses + 1,
                last_used_at = %s
            WHERE id = %s
        ''', (datetime.now(), link['id']))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم استخدام الرابط بنجاح',
            'transaction_id': transaction_id,
            'amount': link['amount']
        })
        
    except Exception as e:
        print(f"❌ خطأ في استخدام الرابط: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/transfer-links/my-links', methods=['GET'])
def get_my_transfer_links():
    """الحصول على روابط المستخدم مع فلترة"""
    try:
        member_id = request.args.get('member_id')
        status_filter = request.args.get('status', 'all')  # all, active, expired, used, inactive
        
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # بناء شرط الفلترة
        status_condition = ""
        if status_filter == 'active':
            status_condition = "AND is_active = true AND expires_at > NOW() AND current_uses < max_uses"
        elif status_filter == 'expired':
            status_condition = "AND expires_at <= NOW()"
        elif status_filter == 'used':
            status_condition = "AND current_uses >= max_uses"
        elif status_filter == 'inactive':
            status_condition = "AND is_active = false"
        
        cursor.execute(f'''
            SELECT * FROM transfer_links
            WHERE creator_member_id = %s {status_condition}
            ORDER BY created_at DESC
            LIMIT 100
        ''', (member_id,))
        
        links = cursor.fetchall()
        conn.close()
        
        # إضافة معلومات الصلاحية
        for link in links:
            link['is_valid'] = (
                link['is_active'] and
                datetime.now() < link['expires_at'] and
                link['current_uses'] < link['max_uses']
            )
            link['full_link'] = f"{request.host_url.rstrip('/')}/transfer-link/{link['link_code']}"
        
        return jsonify({
            'success': True,
            'links': [dict(l) for l in links]
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب الروابط: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/transfer-links/<int:link_id>/deactivate', methods=['PUT'])
def deactivate_transfer_link(link_id):
    """إلغاء تفعيل رابط التحويل"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE transfer_links SET is_active = FALSE WHERE id = %s
        ''', (link_id,))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم إلغاء تفعيل الرابط'
        })
        
    except Exception as e:
        print(f"❌ خطأ في إلغاء التفعيل: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


# 8. عكس التحويل (Reverse Transfer)
@app.route('/api/transfers/<transaction_id>/reverse', methods=['POST'])
def reverse_transfer(transaction_id):
    """عكس التحويل (خلال 45 دقيقة)"""
    try:
        data = request.json
        member_id = data.get('member_id')
        reason = data.get('reason', '')
        
        if not member_id:
            return jsonify({'success': False, 'message': 'معرف المستخدم مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب التحويل
        cursor.execute('''
            SELECT * FROM point_transfers WHERE transaction_id = %s
        ''', (transaction_id,))
        
        transfer = cursor.fetchone()
        
        if not transfer:
            conn.close()
            return jsonify({'success': False, 'message': 'التحويل غير موجود'}), 404
        
        # التحقق من الصلاحيات
        if transfer['sender_member_id'] != member_id:
            conn.close()
            return jsonify({'success': False, 'message': 'فقط المُرسل يمكنه عكس التحويل'}), 403
        
        # التحقق من الحالة
        if transfer['status'] != 'completed':
            conn.close()
            return jsonify({'success': False, 'message': 'لا يمكن عكس هذا التحويل'}), 400
        
        if transfer['is_reversed']:
            conn.close()
            return jsonify({'success': False, 'message': 'تم عكس هذا التحويل مسبقاً'}), 400
        
        if not transfer['can_reverse']:
            conn.close()
            return jsonify({'success': False, 'message': 'لا يمكن عكس هذا التحويل'}), 400
        
        # التحقق من المدة (45 دقيقة)
        time_diff = datetime.now() - transfer['created_at']
        if time_diff.total_seconds() > 45 * 60:
            conn.close()
            return jsonify({'success': False, 'message': 'انتهت مدة إمكانية عكس التحويل (45 دقيقة)'}), 400
        
        # التحقق من رصيد المستلم
        cursor.execute('''
            SELECT points FROM users WHERE member_id = %s
        ''', (transfer['recipient_member_id'],))
        
        recipient = cursor.fetchone()
        if not recipient or recipient['points'] < transfer['amount']:
            conn.close()
            return jsonify({'success': False, 'message': 'رصيد المستلم غير كافٍ لعكس التحويل'}), 400
        
        # عكس التحويل
        reverse_transaction_id = f"REV-{transaction_id}"
        
        cursor.execute('''
            INSERT INTO point_transfers 
            (transaction_id, sender_email, recipient_email, sender_member_id, recipient_member_id, amount, reason, status, is_reversed)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (reverse_transaction_id, transfer['recipient_email'], transfer['sender_email'], 
              transfer['recipient_member_id'], transfer['sender_member_id'],
              transfer['amount'], f"عكس تحويل - {reason}", 'completed', True))
        
        # تحديث الأرصدة
        cursor.execute('''
            UPDATE users SET points = points + %s WHERE member_id = %s
        ''', (transfer['amount'], transfer['sender_member_id']))
        
        cursor.execute('''
            UPDATE users SET points = points - %s WHERE member_id = %s
        ''', (transfer['amount'], transfer['recipient_member_id']))
        
        # تحديث التحويل الأصلي
        cursor.execute('''
            UPDATE point_transfers 
            SET is_reversed = TRUE,
                reversed_at = %s,
                reverse_reason = %s,
                status = 'reversed'
            WHERE transaction_id = %s
        ''', (datetime.now(), reason, transaction_id))
        
        # إرسال إشعارات
        for user_member_id in [transfer.get('sender_member_id'), transfer.get('recipient_member_id')]:
            cursor.execute('''
                SELECT id, email FROM users WHERE member_id = %s
            ''', (user_member_id,))
            
            user = cursor.fetchone()
            if user:
                cursor.execute('''
                    INSERT INTO notifications (user_id, user_email, type, title, message, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                ''', (
                    user['id'],
                    user['email'],
                    'transfer_reversed',
                    '🔄 تم عكس التحويل',
                    f'تم عكس التحويل رقم {transaction_id}',
                    datetime.now()
                ))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم عكس التحويل بنجاح',
            'reverse_transaction_id': reverse_transaction_id
        })
        
    except Exception as e:
        print(f"❌ خطأ في عكس التحويل: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

# إضافة APIs جديدة للإشعارات المحسنة

@app.route('/api/notifications/categories', methods=['GET'])
def get_notification_categories():
    """جلب فئات الإشعارات المتاحة"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        cursor.execute("""
            SELECT DISTINCT category, COUNT(*) as count
            FROM notification_templates 
            WHERE is_active = TRUE
            GROUP BY category
            ORDER BY category
        """)
        
        categories = cursor.fetchall()
        conn.close()
        
        return jsonify({
            'success': True,
            'categories': [dict(cat) for cat in categories]
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/notifications/clear-read', methods=['DELETE'])
@token_required
def clear_read_notifications(current_user):
    """مسح جميع الإشعارات المقروءة"""
    try:
        user_id = current_user.get('user_id')
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor()
        
        cursor.execute("""
            DELETE FROM notifications 
            WHERE user_id = %s AND is_read = TRUE
        """, (user_id,))
        
        deleted_count = cursor.rowcount
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': f'تم مسح {deleted_count} إشعار مقروء',
            'deleted_count': deleted_count
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/notifications/bulk-action', methods=['POST'])
def bulk_notification_action():
    """إجراءات جماعية على الإشعارات"""
    try:
        data = request.json
        user_id = data.get('user_id', '1')
        action = data.get('action')  # mark_read, mark_unread, delete
        notification_ids = data.get('notification_ids', [])
        
        if not user_id or not action:
            return jsonify({'success': False, 'message': 'بيانات غير مكتملة'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor()
        affected_count = 0
        
        if notification_ids:
            # إجراء على إشعارات محددة
            placeholders = ','.join(['%s'] * len(notification_ids))
            
            if action == 'mark_read':
                cursor.execute(f"""
                    UPDATE notifications 
                    SET is_read = TRUE 
                    WHERE user_id = %s AND id IN ({placeholders})
                """, [user_id] + notification_ids)
                
            elif action == 'mark_unread':
                cursor.execute(f"""
                    UPDATE notifications 
                    SET is_read = FALSE 
                    WHERE user_id = %s AND id IN ({placeholders})
                """, [user_id] + notification_ids)
                
            elif action == 'delete':
                cursor.execute(f"""
                    DELETE FROM notifications 
                    WHERE user_id = %s AND id IN ({placeholders})
                """, [user_id] + notification_ids)
            
            affected_count = cursor.rowcount
        else:
            # إجراء على جميع الإشعارات
            if action == 'mark_all_read':
                cursor.execute("""
                    UPDATE notifications 
                    SET is_read = TRUE 
                    WHERE user_id = %s AND is_read = FALSE
                """, (user_id,))
                affected_count = cursor.rowcount
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': f'تم تنفيذ العملية على {affected_count} إشعار',
            'affected_count': affected_count
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/notifications/admin-broadcast', methods=['POST'])
def admin_broadcast_notification():
    """إرسال إشعار جماعي من الإدارة"""
    try:
        data = request.json
        admin_key = data.get('admin_key')
        title = data.get('title')
        message = data.get('message')
        target_users = data.get('target_users', 'all')  # all, active, specific_ids
        user_ids = data.get('user_ids', [])
        priority = data.get('priority', 'normal')
        category = data.get('category', 'admin')
        expires_hours = data.get('expires_hours', 24)
        
        # تحقق من صلاحية الإدارة (يمكن تحسينها)
        if admin_key != 'roger-admin-2024':
            return jsonify({'success': False, 'message': 'غير مصرح'}), 403
        
        if not title or not message:
            return jsonify({'success': False, 'message': 'العنوان والرسالة مطلوبان'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # تحديد المستخدمين المستهدفين
        if target_users == 'all':
            cursor.execute("SELECT id, email FROM users")
        elif target_users == 'active':
            cursor.execute("SELECT id, email FROM users WHERE last_login >= NOW() - INTERVAL '30 days'")
        elif target_users == 'specific' and user_ids:
            placeholders = ','.join(['%s'] * len(user_ids))
            cursor.execute(f"SELECT id, email FROM users WHERE id IN ({placeholders})", user_ids)
        else:
            return jsonify({'success': False, 'message': 'هدف غير صحيح'}), 400
        
        target_users_data = cursor.fetchall()
        
        # إرسال الإشعارات
        sent_count = 0
        expires_at = datetime.now() + timedelta(hours=expires_hours)
        
        for user in target_users_data:
            try:
                cursor.execute("""
                    INSERT INTO notifications 
                    (user_id, user_email, type, title, message, priority, category, expires_at, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
                """, (user['id'], user['email'], 'admin_broadcast', title, message, priority, category, expires_at))
                sent_count += 1
            except Exception as e:
                print(f"فشل إرسال الإشعار للمستخدم {user['id']}: {e}")
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': f'تم إرسال الإشعار إلى {sent_count} مستخدم',
            'sent_count': sent_count,
            'total_users': len(target_users_data)
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# ==============================================
# 🔄 تحديث دوال إرسال الإشعارات لاستخدام القوالب
# ==============================================
# 📱 Notifications API Endpoints
# ==============================================

@app.route('/notifications')
def notifications_page():
    """صفحة الإشعارات"""
    # مع JWT، الحماية تتم في Frontend و APIs
    # الصفحة نفسها متاحة، لكن APIs محمية
    return render_template('notifications.html')

@app.route('/referral')
def referral_page():
    """صفحة كود الدعوة"""
    return render_template('referral.html')

# ==============================================
# 🎁 Referral System API Endpoints
# ==============================================

@app.route('/api/referral/data', methods=['GET'])
@token_required
def get_referral_data(current_user):
    """جلب بيانات نظام الإحالة للمستخدم"""
    try:
        user_id = current_user.get('user_id')
        email = request.args.get('email', current_user.get('email'))
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب كود الإحالة الخاص بالمستخدم
        cursor.execute("""
            SELECT referral_code, member_id, full_name, email 
            FROM users 
            WHERE id = %s
        """, (user_id,))
        
        user_data = cursor.fetchone()
        
        if not user_data or not user_data['referral_code']:
            conn.close()
            return jsonify({'success': False, 'error': 'لم يتم العثور على كود الإحالة'}), 404
        
        # جلب إحصائيات الإحالات
        cursor.execute("""
            SELECT 
                COUNT(*) as total_referrals,
                COUNT(CASE WHEN status = 'completed' THEN 1 END) as completed_referrals,
                SUM(CASE WHEN reward_given = TRUE THEN reward_points ELSE 0 END) as total_earned
            FROM referrals
            WHERE referrer_email = %s
        """, (email,))
        
        stats = cursor.fetchone()
        
        # جلب قائمة الإحالات
        cursor.execute("""
            SELECT 
                r.*,
                u.full_name as referred_name
            FROM referrals r
            LEFT JOIN users u ON r.referred_email = u.email
            WHERE r.referrer_email = %s
            ORDER BY r.created_at DESC
            LIMIT 50
        """, (email,))
        
        referrals = cursor.fetchall()
        
        conn.close()
        
        return jsonify({
            'success': True,
            'referral_code': user_data['referral_code'],
            'member_id': user_data['member_id'],
            'total_referrals': stats['total_referrals'] or 0,
            'completed_referrals': stats['completed_referrals'] or 0,
            'total_earned': stats['total_earned'] or 0,
            'referrals': [dict(ref) for ref in referrals]
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب بيانات الإحالة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/referral/validate', methods=['POST'])
def validate_referral_code():
    """التحقق من صحة كود الإحالة"""
    try:
        data = request.json
        referral_code = data.get('referral_code')
        
        if not referral_code:
            return jsonify({'success': False, 'error': 'كود الإحالة مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # التحقق من وجود الكود
        cursor.execute("""
            SELECT id, email, full_name, member_id 
            FROM users 
            WHERE referral_code = %s
        """, (referral_code,))
        
        user = cursor.fetchone()
        conn.close()
        
        if user:
            return jsonify({
                'success': True,
                'valid': True,
                'referrer_name': user['full_name']
            })
        else:
            return jsonify({
                'success': True,
                'valid': False,
                'message': 'كود الإحالة غير صحيح'
            })
        
    except Exception as e:
        print(f"❌ خطأ في التحقق من كود الإحالة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/referral/complete', methods=['POST'])
def complete_referral():
    """إتمام عملية الإحالة بعد أول شراء"""
    try:
        data = request.json
        referred_email = data.get('referred_email')
        
        if not referred_email:
            return jsonify({'success': False, 'error': 'البريد الإلكتروني مطلوب'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # البحث عن إحالة معلقة لهذا المستخدم
        cursor.execute("""
            SELECT * FROM referrals 
            WHERE referred_email = %s 
            AND status = 'pending'
            AND reward_given = FALSE
            LIMIT 1
        """, (referred_email,))
        
        referral = cursor.fetchone()
        
        if not referral:
            conn.close()
            return jsonify({'success': False, 'message': 'لا توجد إحالة معلقة'}), 404
        
        # تحديث حالة الإحالة
        cursor.execute("""
            UPDATE referrals 
            SET status = 'completed',
                completed_at = CURRENT_TIMESTAMP,
                reward_given = TRUE,
                reward_points = 50
            WHERE id = %s
        """, (referral['id'],))
        
        # إضافة 50 نقطة للمحيل
        cursor.execute("""
            UPDATE users 
            SET points = points + 50
            WHERE email = %s
        """, (referral['referrer_email'],))
        
        # إنشاء إشعار للمحيل
        cursor.execute("""
            SELECT id, email FROM users WHERE email = %s
        """, (referral['referrer_email'],))
        
        referrer = cursor.fetchone()
        
        if referrer:
            create_notification(
                user_id=referrer['id'],
                user_email=referrer['email'],
                notification_type='referral_success',
                action_data={
                    'referred_email': referred_email,
                    'reward_points': 50
                }
            )
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم إتمام الإحالة بنجاح',
            'reward_points': 50
        })
        
    except Exception as e:
        print(f"❌ خطأ في إتمام الإحالة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/user-info', methods=['GET'])
def get_user_info():
    """جلب معلومات المستخدم من الجلسة"""
    try:
        # في النظام الحالي، نرجع بيانات تجريبية
        # يمكن تطوير هذا لاحقاً ليعمل مع نظام المصادقة الحقيقي
        user_info = {
            'id': 1,
            'member_id': 'TEST001',
            'full_name': 'مستخدم تجريبي',
            'email': 'test@example.com',
            'phone': '123456789',
            'points': 1000,
            'avatar': None
        }
        
        return jsonify({
            'success': True,
            'user': user_info
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/notifications', methods=['GET'])
@token_required
def get_notifications(current_user):
    """جلب إشعارات المستخدم مع فلترة وتصفح محسن"""
    try:
        # استخدام معلومات المستخدم من JWT token
        user_id = current_user.get('user_id')
        user_email = current_user.get('email')
        
        print(f"🔍 JWT User: {user_email} (ID: {user_id})")
        
        # الاتصال بقاعدة البيانات
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب معاملات الفلترة
        page = int(request.args.get('page', 1))
        limit = int(request.args.get('limit', 20))
        notification_type = request.args.get('type', 'all')
        status = request.args.get('status', 'all')
        unread_only = request.args.get('unread_only', 'false').lower() == 'true'
        category = request.args.get('category', 'all')
        priority = request.args.get('priority', 'all')
        from_date = request.args.get('from_date')
        to_date = request.args.get('to_date')
        
        offset = (page - 1) * limit
        
        # بناء شروط الفلترة
        conditions = ["user_id = %s"]
        params = [user_id]
        
        if notification_type != 'all':
            conditions.append("type = %s")
            params.append(notification_type)
        
        if unread_only:
            conditions.append("is_read = false")
        elif status == 'read':
            conditions.append("is_read = true")
        elif status == 'unread':
            conditions.append("is_read = false")
        
        if from_date:
            conditions.append("created_at >= %s")
            params.append(from_date)
        
        if to_date:
            conditions.append("created_at <= %s")
            params.append(to_date + ' 23:59:59')
        
        where_clause = "WHERE " + " AND ".join(conditions)
        
        # جلب إجمالي العدد
        cursor.execute(f"""
            SELECT COUNT(*) as total
            FROM notifications
            {where_clause}
        """, params)
        
        total_count = cursor.fetchone()['total']
        total_pages = (total_count + limit - 1) // limit
        
        # جلب الإشعارات
        cursor.execute(f"""
            SELECT 
                id,
                type,
                title,
                message,
                is_read,
                category,
                created_at
            FROM notifications
            {where_clause}
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s
        """, params + [limit, offset])
        
        notifications = cursor.fetchall()
        
        # جلب عدد الإشعارات غير المقروءة
        cursor.execute("""
            SELECT COUNT(*) as unread_count
            FROM notifications
            WHERE user_id = %s AND is_read = false
        """, (user_id,))
        
        unread_count = cursor.fetchone()['unread_count']
        
        conn.close()
        
        return jsonify({
            'success': True,
            'notifications': [dict(n) for n in notifications],
            'total_count': total_count,
            'unread_count': unread_count,
            'total_pages': total_pages,
            'current_page': page,
            'has_next': page < total_pages,
            'has_prev': page > 1
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب الإشعارات: {str(e)}")
        import traceback
        traceback.print_exc()
        
        # إرجاع رسالة خطأ واضحة
        error_message = str(e)
        if 'relation "notifications" does not exist' in error_message:
            error_message = 'جدول الإشعارات غير موجود. يرجى تشغيل fix_notifications_table.sql'
        elif 'column' in error_message and 'does not exist' in error_message:
            error_message = 'عمود مفقود في جدول الإشعارات. يرجى تشغيل fix_notifications_table.sql'
        
        return jsonify({
            'success': False, 
            'error': error_message,
            'notifications': [],
            'total_count': 0,
            'unread_count': 0
        }), 200  # إرجاع 200 بدلاً من 500 لعرض رسالة واضحة

@app.route('/api/notifications/stats', methods=['GET'])
@token_required
def get_notifications_stats(current_user):
    """جلب إحصائيات الإشعارات"""
    try:
        user_id = current_user.get('user_id')
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # إحصائيات شاملة
        cursor.execute("""
            SELECT 
                COUNT(*) as total,
                COUNT(CASE WHEN is_read = false THEN 1 END) as unread,
                COUNT(CASE WHEN DATE(created_at) = CURRENT_DATE THEN 1 END) as today,
                COUNT(CASE WHEN type IN ('transfer_received', 'request_received', 'support') AND is_read = false THEN 1 END) as important
            FROM notifications
            WHERE user_id = %s
        """, (user_id,))
        
        stats = cursor.fetchone()
        conn.close()
        
        return jsonify({
            'success': True,
            'stats': {
                'total': stats['total'],
                'unread': stats['unread'],
                'today': stats['today'],
                'important': stats['important']
            }
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب إحصائيات الإشعارات: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/notifications/<int:notification_id>/read', methods=['PUT'])
@token_required
def mark_notification_read(current_user, notification_id):
    """تحديد إشعار كمقروء"""
    try:
        user_id = current_user.get('user_id')
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor()
        
        # تحديث فقط إذا كان الإشعار يخص المستخدم الحالي
        cursor.execute("""
            UPDATE notifications 
            SET is_read = true 
            WHERE id = %s AND user_id = %s
        """, (notification_id, user_id))
        
        conn.commit()
        conn.close()
        
        return jsonify({'success': True, 'message': 'تم تحديث الإشعار'})
        
    except Exception as e:
        print(f"❌ خطأ في تحديث الإشعار: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/notifications/mark-all-read', methods=['PUT'])
@token_required
def mark_all_notifications_read(current_user):
    """تحديد جميع الإشعارات كمقروءة"""
    try:
        user_id = current_user.get('user_id')
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor()
        
        cursor.execute("""
            UPDATE notifications 
            SET is_read = true 
            WHERE user_id = %s AND is_read = false
        """, (user_id,))
        
        updated_count = cursor.rowcount
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True, 
            'message': f'تم تحديث {updated_count} إشعار',
            'updated_count': updated_count
        })
        
    except Exception as e:
        print(f"❌ خطأ في تحديث الإشعارات: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/notifications/<int:notification_id>', methods=['DELETE'])
@token_required
def delete_notification(current_user, notification_id):
    """حذف إشعار واحد"""
    try:
        user_id = current_user.get('user_id')
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor()
        
        # حذف فقط إذا كان الإشعار يخص المستخدم الحالي
        cursor.execute("""
            DELETE FROM notifications 
            WHERE id = %s AND user_id = %s
        """, (notification_id, user_id))
        
        deleted_count = cursor.rowcount
        conn.commit()
        conn.close()
        
        if deleted_count > 0:
            return jsonify({'success': True, 'message': 'تم حذف الإشعار'})
        else:
            return jsonify({'success': False, 'message': 'الإشعار غير موجود'}), 404
        
    except Exception as e:
        print(f"❌ خطأ في حذف الإشعار: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500

def create_notification(user_id, user_email, notification_type, title=None, message=None, action_data=None, priority='normal', category='general'):
    """إنشاء إشعار جديد محسن مع قوالب ديناميكية"""
    try:
        conn = get_db_connection()
        if not conn:
            print("❌ خطأ في الاتصال بقاعدة البيانات لإنشاء الإشعار")
            return False
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # التأكد من أن user_id هو integer (database ID)
        actual_user_id = user_id
        if isinstance(user_id, str) and not user_id.isdigit():
            # إذا كان member_id (string مثل "RB123456")، احصل على الـ ID الصحيح
            cursor.execute("SELECT id FROM users WHERE member_id = %s", (user_id,))
            user_record = cursor.fetchone()
            if user_record:
                actual_user_id = user_record['id']
            else:
                print(f"⚠️ لم يتم العثور على المستخدم بـ member_id: {user_id}")
                conn.close()
                return False
        elif isinstance(user_id, str) and user_id.isdigit():
            actual_user_id = int(user_id)
        
        # جلب القالب إذا لم يتم تمرير title/message
        if not title or not message:
            cursor.execute("SELECT * FROM notification_templates WHERE type = %s AND is_active = TRUE", (notification_type,))
            template = cursor.fetchone()
            
            if template and action_data:
                # استبدال المتغيرات في القالب
                final_title = template['title_template']
                final_message = template['message_template']
                
                # استبدال المتغيرات
                for key, value in action_data.items():
                    final_title = final_title.replace(f'{{{key}}}', str(value))
                    final_message = final_message.replace(f'{{{key}}}', str(value))
                    
                title = title or final_title
                message = message or final_message
                priority = template['priority']
                category = template['category']
            else:
                title = title or 'إشعار جديد'
                message = message or 'لديك إشعار جديد'
        
        # إدراج الإشعار
        cursor.execute("""
            INSERT INTO notifications (user_id, user_email, type, title, message, priority, category, metadata, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
            RETURNING id
        """, (actual_user_id, user_email, notification_type, title, message, priority, category, json.dumps(action_data) if action_data else '{}'))
        
        notification_id = cursor.fetchone()['id']
        
        conn.commit()
        conn.close()
        
        print(f"✅ تم إنشاء إشعار محسن للمستخدم {actual_user_id}: {title}")
        return notification_id
        
    except Exception as e:
        print(f"❌ خطأ في إنشاء الإشعار: {str(e)}")
        return False

##########################################
# 🎁 Referrals System APIs
##########################################

@app.route('/api/referrals/my-code', methods=['GET'])
@token_required
def get_my_referral_code(current_user):
    """الحصول على كود الإحالة الخاص بالمستخدم مع الإحصائيات"""
    try:
        user_id = current_user.get('user_id')
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب كود الإحالة
        cursor.execute("""
            SELECT referral_code FROM users WHERE id = %s
        """, (user_id,))
        
        user_data = cursor.fetchone()
        if not user_data or not user_data['referral_code']:
            conn.close()
            return jsonify({'success': False, 'error': 'كود الإحالة غير موجود'}), 404
        
        referral_code = user_data['referral_code']
        
        # جلب إحصائيات الإحالات
        cursor.execute("""
            SELECT COUNT(*) as total_referrals
            FROM users
            WHERE referred_by = %s
        """, (referral_code,))
        
        stats = cursor.fetchone()
        total_referrals = stats['total_referrals'] if stats else 0
        
        # حساب النقاط المكتسبة من الإحالات (50 نقطة لكل إحالة)
        total_points = total_referrals * 50
        
        # جلب قائمة الإحالات الناجحة
        cursor.execute("""
            SELECT full_name as referred_name, email as referred_email, created_at
            FROM users
            WHERE referred_by = %s
            ORDER BY created_at DESC
            LIMIT 50
        """, (referral_code,))
        
        referrals = cursor.fetchall()
        
        conn.close()
        
        return jsonify({
            'success': True,
            'referral_code': referral_code,
            'total_referrals': total_referrals,
            'total_points': total_points,
            'referrals': [dict(r) for r in referrals]
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب كود الإحالة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/referrals/validate/<code>', methods=['GET'])
def check_referral_code(code):
    """التحقق من صحة كود الإحالة"""
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'error': 'خطأ في الاتصال'}), 500
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # التحقق من وجود الكود
        cursor.execute("""
            SELECT id, full_name, email, referral_code
            FROM users
            WHERE referral_code = %s
        """, (code.upper(),))
        
        user = cursor.fetchone()
        conn.close()
        
        if user:
            return jsonify({
                'success': True,
                'valid': True,
                'referrer_name': user['full_name']
            })
        else:
            return jsonify({
                'success': True,
                'valid': False,
                'message': 'كود الإحالة غير صحيح'
            })
        
    except Exception as e:
        print(f"❌ خطأ في التحقق من كود الإحالة: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


def process_referral_reward(referred_by_code, new_user_id, new_user_email, new_user_name):
    """معالجة مكافأة الإحالة الناجحة"""
    try:
        print(f"🎯 [STEP 1] فتح اتصال قاعدة البيانات...")
        conn = get_db_connection()
        if not conn:
            print(f"❌ [STEP 1] فشل الاتصال بقاعدة البيانات")
            return False
        
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        print(f"✅ [STEP 1] تم الاتصال بنجاح")
        
        # جلب بيانات المُحيل
        print(f"🎯 [STEP 2] البحث عن المُحيل بالكود: {referred_by_code.upper()}")
        cursor.execute("""
            SELECT id, email, full_name, member_id, points
            FROM users
            WHERE referral_code = %s
        """, (referred_by_code.upper(),))
        
        referrer = cursor.fetchone()
        
        if not referrer:
            print(f"❌ [STEP 2] لم يتم العثور على المُحيل بالكود: {referred_by_code}")
            conn.close()
            return False
        
        print(f"✅ [STEP 2] تم العثور على المُحيل: {referrer['full_name']} (ID: {referrer['id']}, نقاط حالية: {referrer['points']})")
        
        # 🎁 إضافة 50 نقطة للمُحيل (صاحب الكود)
        print(f"🎯 [STEP 3] إضافة 50 نقطة للمُحيل...")
        cursor.execute("""
            UPDATE users
            SET points = points + 50
            WHERE id = %s
        """, (referrer['id'],))
        print(f"✅ [STEP 3] تم تحديث نقاط المُحيل ({cursor.rowcount} صف)")
        
        # تسجيل المعاملة للمُحيل
        print(f"🎯 [STEP 4] تسجيل معاملة المُحيل...")
        cursor.execute("""
            INSERT INTO point_transactions 
            (user_email, transaction_type, points, reason, created_at)
            VALUES (%s, 'referral_reward', 50, %s, NOW())
        """, (referrer['email'], f'مكافأة إحالة: {new_user_name}'))
        print(f"✅ [STEP 4] تم تسجيل المعاملة")
        
        # إرسال إشعار للمُحيل
        print(f"🎯 [STEP 5] إرسال إشعار للمُحيل...")
        create_notification(
            user_id=referrer['id'],
            user_email=referrer['email'],
            notification_type='referral_success',
            action_data={
                'referred_name': new_user_name,
                'points': 50
            }
        )
        print(f"✅ [STEP 5] تم إرسال الإشعار")
        
        # 🎁 إضافة 50 نقطة للمستخدم الجديد أيضاً
        print(f"🎯 [STEP 6] إضافة 50 نقطة للمستخدم الجديد (ID: {new_user_id})...")
        cursor.execute("""
            UPDATE users
            SET points = points + 50
            WHERE id = %s
        """, (new_user_id,))
        print(f"✅ [STEP 6] تم تحديث نقاط المستخدم الجديد ({cursor.rowcount} صف)")
        
        # تسجيل المعاملة للمستخدم الجديد
        print(f"🎯 [STEP 7] تسجيل معاملة المستخدم الجديد...")
        cursor.execute("""
            INSERT INTO point_transactions 
            (user_email, transaction_type, points, reason, created_at)
            VALUES (%s, 'referral_bonus', 50, %s, NOW())
        """, (new_user_email, f'مكافأة التسجيل بكود: {referred_by_code}'))
        print(f"✅ [STEP 7] تم تسجيل المعاملة")
        
        # إرسال إشعار للمستخدم الجديد
        print(f"🎯 [STEP 8] إرسال إشعار للمستخدم الجديد...")
        create_notification(
            user_id=new_user_id,
            user_email=new_user_email,
            notification_type='welcome_bonus',
            action_data={
                'referrer_name': referrer['full_name'],
                'points': 50
            }
        )
        print(f"✅ [STEP 8] تم إرسال الإشعار")
        
        # حفظ التغييرات
        print(f"🎯 [STEP 9] حفظ التغييرات في قاعدة البيانات...")
        conn.commit()
        print(f"✅ [STEP 9] تم حفظ التغييرات بنجاح")
        
        conn.close()
        print(f"✅ [STEP 10] تم إغلاق الاتصال")
        
        print(f"🎉 ✅ اكتملت معالجة مكافأة الإحالة بنجاح:")
        print(f"   - المُحيل: {referrer['full_name']} حصل على +50 نقطة (من {referrer['points']} إلى {referrer['points'] + 50})")
        print(f"   - المستخدم الجديد: {new_user_name} حصل على +50 نقطة")
        return True
        
    except Exception as e:
        print(f"❌ [ERROR] خطأ في معالجة مكافأة الإحالة: {str(e)}")
        import traceback
        print(f"❌ [TRACEBACK]:")
        traceback.print_exc()
        try:
            if conn:
                conn.close()
        except:
            pass
        return False


def send_transfer_notification(sender_id, sender_email, sender_name, recipient_id, recipient_email, recipient_name, amount, transaction_id):
    """إرسال إشعارات التحويل للطرفين باستخدام القوالب"""
    
    # إشعار للمرسل
    create_notification(
        user_id=sender_id,
        user_email=sender_email,
        notification_type='transfer_sent',
        action_data={
            'amount': amount, 
            'recipient_name': recipient_name,
            'transaction_id': transaction_id
        }
    )
    
    # إشعار للمستلم
    create_notification(
        user_id=recipient_id,
        user_email=recipient_email,
        notification_type='transfer_received',
        action_data={
            'amount': amount, 
            'sender_name': sender_name,
            'transaction_id': transaction_id
        }
    )

def send_request_notification(requester_id, requester_email, requester_name, target_id, target_email, target_name, amount, request_id, status='received'):
    """إرسال إشعارات طلبات التحويل باستخدام القوالب"""
    
    if status == 'received':
        # إشعار للمستلم
        create_notification(
            user_id=target_id,
            user_email=target_email,
            notification_type='request_received',
            action_data={
                'requester_name': requester_name,
                'amount': amount,
                'request_id': request_id
            }
        )
    
    elif status == 'accepted':
        # إشعار للطالب بقبول الطلب
        create_notification(
            user_id=requester_id,
            user_email=requester_email,
            notification_type='request_accepted',
            action_data={
                'target_name': target_name,
                'amount': amount,
                'request_id': request_id
            }
        )
    
    elif status == 'rejected':
        # إشعار للطالب برفض الطلب
        create_notification(
            user_id=requester_id,
            user_email=requester_email,
            notification_type='request_rejected',
            action_data={
                'target_name': target_name,
                'amount': amount,
                'request_id': request_id
            }
        )

def send_link_notification(creator_id, creator_email, creator_name, amount, link_code, status='created'):
    """إرسال إشعارات الروابط"""
    
    if status == 'created':
        create_notification(
            user_id=creator_id,
            user_email=creator_email,
            notification_type='link_created',
            action_data={
                'amount': amount,
                'link_code': link_code
            }
        )
    elif status == 'used':
        create_notification(
            user_id=creator_id,
            user_email=creator_email,
            notification_type='link_used',
            action_data={
                'amount': amount,
                'link_code': link_code,
                'user_name': creator_name  # اسم من استخدم الرابط
            }
        )

def send_favorite_notification(user_id, user_email, favorited_by_name):
    """إشعار إضافة للمفضلة"""
    create_notification(
        user_id=user_id,
        user_email=user_email,
        notification_type='favorite_added',
        action_data={
            'user_name': favorited_by_name
        }
    )

def send_balance_alert(user_id, user_email, current_balance, threshold=100):
    """إشعار انخفاض الرصيد"""
    create_notification(
        user_id=user_id,
        user_email=user_email,
        notification_type='balance_low',
        action_data={
            'current_balance': current_balance,
            'threshold': threshold
        },
        priority='high'
    )

def send_welcome_notification(user_id, user_email, user_name):
    """إشعار الترحيب للمستخدمين الجدد"""
    create_notification(
        user_id=user_id,
        user_email=user_email,
        notification_type='welcome',
        action_data={
            'user_name': user_name
        }
    )

def send_security_alert(user_id, user_email, alert_type, details):
    """إرسال تنبيهات أمنية"""
    create_notification(
        user_id=user_id,
        user_email=user_email,
        notification_type='security_alert',
        action_data={
            'alert_type': alert_type,
            'details': details
        },
        priority='urgent'
    )

def send_account_update_notification(user_id, user_email, update_type, details):
    """إرسال إشعارات تحديث الحساب"""
    
    titles = {
        'password_changed': 'تم تغيير كلمة المرور',
        'email_changed': 'تم تغيير البريد الإلكتروني',
        'profile_updated': 'تم تحديث الملف الشخصي',
        'security_alert': 'تنبيه أمني'
    }
    
    messages = {
        'password_changed': 'تم تغيير كلمة المرور الخاصة بحسابك بنجاح',
        'email_changed': f'تم تغيير البريد الإلكتروني إلى {details.get("new_email", "")}',
        'profile_updated': 'تم تحديث معلومات الملف الشخصي',
        'security_alert': details.get('message', 'تم اكتشاف نشاط مشبوه في حسابك')
    }
    
    create_notification(
        user_id=user_id,
        user_email=user_email,
        notification_type='account_update',
        title=titles.get(update_type, 'تحديث حساب'),
        message=messages.get(update_type, details.get('message', 'تم تحديث حسابك')),
        action_data={'update_type': update_type, 'details': details}
    )

def send_system_notification(user_id, user_email, title, message, action_data=None):
    """إرسال إشعار من النظام"""
    
    create_notification(
        user_id=user_id,
        user_email=user_email,
        notification_type='system',
        title=title,
        message=message,
        action_data=action_data
    )

def send_support_notification(user_id, user_email, title, message, action_data=None):
    """إرسال إشعار من الدعم الفني"""
    
    create_notification(
        user_id=user_id,
        user_email=user_email,
        notification_type='support',
        title=title,
        message=message,
        action_data=action_data
    )


# ================================
# 📊 Dashboard Analytics APIs
# ================================

@app.route('/dashboard')
def dashboard():
    """صفحة لوحة الإحصائيات"""
    return render_template('dashboard.html')

@app.route('/api/admin/dashboard/stats', methods=['GET'])
def get_dashboard_stats():
    """جلب إحصائيات Dashboard"""
    try:
        period = request.args.get('period', 'today')  # today, week, month, year, all
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # تحديد الفترة الزمنية
        date_filter = ""
        if period == 'today':
            date_filter = "AND DATE(created_at) = CURRENT_DATE"
        elif period == 'week':
            date_filter = "AND created_at >= NOW() - INTERVAL '7 days'"
        elif period == 'month':
            date_filter = "AND created_at >= NOW() - INTERVAL '30 days'"
        elif period == 'year':
            date_filter = "AND created_at >= NOW() - INTERVAL '365 days'"
        
        # ===== إحصائيات أساسية =====
        
        # إجمالي العملاء
        cursor.execute(f"""
            SELECT COUNT(*) as total,
                   COUNT(CASE WHEN created_at >= NOW() - INTERVAL '7 days' THEN 1 END) as this_week,
                   COUNT(CASE WHEN created_at >= NOW() - INTERVAL '14 days' 
                              AND created_at < NOW() - INTERVAL '7 days' THEN 1 END) as last_week
            FROM users
            WHERE 1=1 {date_filter if period != 'all' else ''}
        """)
        customers_row = cursor.fetchone()
        customers_stats = {
            'total': int(customers_row['total']) if customers_row else 0,
            'this_week': int(customers_row['this_week']) if customers_row else 0,
            'last_week': int(customers_row['last_week']) if customers_row else 0
        }
        
        # إجمالي النقاط المكتسبة
        cursor.execute(f"""
            SELECT 
                COALESCE(SUM(CASE WHEN reason LIKE '%إضافة%' OR reason LIKE '%شراء%' OR reason LIKE '%إحالة%' 
                              THEN points ELSE 0 END), 0) as earned,
                COALESCE(SUM(CASE WHEN reason LIKE '%استبدال%' OR reason LIKE '%خصم%' 
                              THEN ABS(points) ELSE 0 END), 0) as used
            FROM point_transactions
            WHERE 1=1 {date_filter.replace('created_at', 'created_at')}
        """)
        points_row = cursor.fetchone()
        points_stats = {
            'earned': int(points_row['earned']) if points_row else 0,
            'used': int(points_row['used']) if points_row else 0
        }
        
        # متوسط النقاط لكل عميل
        cursor.execute("SELECT COALESCE(AVG(points), 0) as avg_points FROM users")
        avg_result = cursor.fetchone()
        avg_points = float(avg_result['avg_points']) if avg_result else 0
        
        # التحويلات اليوم
        cursor.execute("""
            SELECT COUNT(*) as count FROM point_transfers 
            WHERE DATE(created_at) = CURRENT_DATE
        """)
        transfers_result = cursor.fetchone()
        today_transfers = int(transfers_result['count']) if transfers_result else 0
        
        # معدل النشاط (العملاء النشطون في آخر 30 يوم)
        cursor.execute("""
            SELECT 
                COALESCE(COUNT(DISTINCT user_email) * 100.0 / NULLIF((SELECT COUNT(*) FROM users), 0), 0) as rate
            FROM point_transactions
            WHERE created_at >= NOW() - INTERVAL '30 days'
        """)
        activity_result = cursor.fetchone()
        activity_rate = float(activity_result['rate']) if activity_result else 0
        
        # ===== بيانات الرسوم البيانية =====
        
        # نمو العملاء (آخر 7 أيام)
        cursor.execute("""
            SELECT 
                TO_CHAR(DATE(created_at), 'DD/MM') as date,
                COUNT(*) as count
            FROM users
            WHERE created_at >= NOW() - INTERVAL '7 days'
            GROUP BY DATE(created_at)
            ORDER BY DATE(created_at)
        """)
        customers_growth = cursor.fetchall()
        
        # توزيع النقاط
        cursor.execute("""
            SELECT 
                CASE 
                    WHEN points < 100 THEN '0-99'
                    WHEN points < 500 THEN '100-499'
                    WHEN points < 1000 THEN '500-999'
                    WHEN points < 5000 THEN '1000-4999'
                    ELSE '5000+'
                END as range,
                CASE 
                    WHEN points < 100 THEN 1
                    WHEN points < 500 THEN 2
                    WHEN points < 1000 THEN 3
                    WHEN points < 5000 THEN 4
                    ELSE 5
                END as sort_order,
                COUNT(*) as count
            FROM users
            GROUP BY 1, 2
            ORDER BY 2
        """)
        points_distribution = cursor.fetchall()
        
        # المعاملات حسب النوع
        cursor.execute(f"""
            SELECT 
                CASE 
                    WHEN reason LIKE '%شراء%' THEN 'شراء'
                    WHEN reason LIKE '%إحالة%' THEN 'إحالة'
                    WHEN reason LIKE '%استبدال%' THEN 'استبدال'
                    WHEN reason LIKE '%تحويل%' THEN 'تحويل'
                    ELSE 'أخرى'
                END as type,
                COUNT(*) as count
            FROM point_transactions
            WHERE 1=1 {date_filter.replace('created_at', 'created_at')}
            GROUP BY type
        """)
        transactions_by_type = cursor.fetchall()
        
        # النشاط الأسبوعي
        cursor.execute("""
            SELECT 
                EXTRACT(DOW FROM created_at) as day,
                COUNT(*) as count
            FROM point_transactions
            WHERE created_at >= NOW() - INTERVAL '7 days'
            GROUP BY day
            ORDER BY day
        """)
        weekly_activity_raw = cursor.fetchall()
        
        # ترتيب أيام الأسبوع (السبت = 0)
        weekly_activity = [0] * 7
        for row in weekly_activity_raw:
            day_index = int(row['day'])
            # تحويل من Sunday=0 إلى Saturday=0
            adjusted_index = (day_index + 1) % 7
            weekly_activity[adjusted_index] = row['count']
        
        # ===== أفضل 10 عملاء =====
        cursor.execute("""
            SELECT 
                u.id, u.member_id, u.full_name, u.points, u.created_at,
                COUNT(DISTINCT pt.id) as transactions_count,
                COUNT(DISTINCT ptr.id) as transfers_count
            FROM users u
            LEFT JOIN point_transactions pt ON u.email = pt.user_email
            LEFT JOIN point_transfers ptr ON u.member_id = ptr.sender_id
            GROUP BY u.id, u.member_id, u.full_name, u.points, u.created_at
            ORDER BY u.points DESC
            LIMIT 10
        """)
        top_customers = cursor.fetchall()
        
        # ===== النشاطات الأخيرة =====
        recent_activity = []
        
        # عملاء جدد
        cursor.execute("""
            SELECT full_name, created_at
            FROM users
            ORDER BY created_at DESC
            LIMIT 5
        """)
        new_customers = cursor.fetchall()
        for customer in new_customers:
            time_diff = datetime.now() - customer['created_at']
            if time_diff.days > 0:
                time_ago = f"منذ {time_diff.days} يوم"
            elif time_diff.seconds // 3600 > 0:
                time_ago = f"منذ {time_diff.seconds // 3600} ساعة"
            else:
                time_ago = f"منذ {time_diff.seconds // 60} دقيقة"
                
            recent_activity.append({
                'type': 'new_customer',
                'title': f"🎉 انضم {customer['full_name']} للنظام",
                'time_ago': time_ago
            })
        
        # معاملات حديثة
        cursor.execute("""
            SELECT u.full_name, pt.points, pt.reason, pt.created_at
            FROM point_transactions pt
            JOIN users u ON pt.user_email = u.email
            ORDER BY pt.created_at DESC
            LIMIT 5
        """)
        recent_transactions = cursor.fetchall()
        for trans in recent_transactions:
            time_diff = datetime.now() - trans['created_at']
            if time_diff.days > 0:
                time_ago = f"منذ {time_diff.days} يوم"
            elif time_diff.seconds // 3600 > 0:
                time_ago = f"منذ {time_diff.seconds // 3600} ساعة"
            else:
                time_ago = f"منذ {time_diff.seconds // 60} دقيقة"
                
            recent_activity.append({
                'type': 'transfer',
                'title': f"⭐ {trans['full_name']}: {trans['reason']}",
                'time_ago': time_ago
            })
        
        conn.close()
        
        # تجهيز البيانات للإرسال
        response = {
            'success': True,
            'stats': {
                'total_customers': customers_stats['total'],
                'customers_change': customers_stats['this_week'] - customers_stats['last_week'],
                'total_points_earned': points_stats['earned'],
                'total_points_used': points_stats['used'],
                'avg_points': avg_points,
                'today_transfers': today_transfers,
                'activity_rate': round(activity_rate, 1)
            },
            'charts': {
                'customers_growth': {
                    'labels': [row['date'] for row in customers_growth],
                    'data': [row['count'] for row in customers_growth]
                },
                'points_distribution': {
                    'labels': [row['range'] for row in points_distribution],
                    'data': [row['count'] for row in points_distribution]
                },
                'transactions_by_type': {
                    'labels': [row['type'] for row in transactions_by_type],
                    'data': [row['count'] for row in transactions_by_type]
                },
                'weekly_activity': {
                    'data': weekly_activity
                }
            },
            'top_customers': [{
                'id': c['id'],
                'full_name': c['full_name'],
                'points': c['points'],
                'transactions_count': c['transactions_count'],
                'transfers_count': c['transfers_count'],
                'created_at': c['created_at'].isoformat()
            } for c in top_customers],
            'recent_activity': recent_activity
        }
        
        return jsonify(response)
        
    except Exception as e:
        print(f"❌ خطأ في جلب إحصائيات Dashboard: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'message': f'خطأ في جلب الإحصائيات: {str(e)}'
        }), 500


# ==================== Support Tickets APIs ====================

@app.route('/support')
def support_page():
    """صفحة الدعم الفني"""
    return render_template('support.html')


@app.route('/support/ticket/<ticket_number>')
def ticket_details_page(ticket_number):
    """صفحة تفاصيل تذكرة محددة"""
    return render_template('ticket_details.html')


@app.route('/api/support/create-ticket', methods=['POST'])
def create_support_ticket():
    """إنشاء تذكرة دعم جديدة"""
    try:
        # Get form data
        full_name = request.form.get('full_name')
        phone = request.form.get('phone')
        email = request.form.get('email')
        subject = request.form.get('subject')
        description = request.form.get('description')
        user_email = request.form.get('user_email')  # للمستخدمين المسجلين
        user_id = request.form.get('user_id')  # ID المستخدم الثابت
        
        # Validate required fields
        if not all([full_name, phone, email, subject, description]):
            return jsonify({
                'success': False,
                'error': 'جميع الحقول مطلوبة'
            }), 400
        
        # Generate unique ticket number
        ticket_number = f"SUP-{datetime.now().strftime('%Y%m%d')}-{random.randint(1000, 9999)}"
        
        # Handle file upload
        attachment_url = None
        if 'attachment' in request.files:
            file = request.files['attachment']
            if file and file.filename:
                # Create uploads directory if not exists
                uploads_dir = os.path.join(os.getcwd(), 'uploads')
                os.makedirs(uploads_dir, exist_ok=True)
                
                # Secure filename and save
                from werkzeug.utils import secure_filename
                filename = secure_filename(file.filename)
                
                # Add timestamp to filename to avoid conflicts
                timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
                name, ext = os.path.splitext(filename)
                unique_filename = f"{name}_{timestamp}{ext}"
                
                file_path = os.path.join(uploads_dir, unique_filename)
                file.save(file_path)
                
                attachment_url = unique_filename
                print(f"✅ تم حفظ المرفق: {unique_filename}")
        
        # Get user_id from database if logged in
        actual_user_id = None
        if user_id:
            actual_user_id = int(user_id)
        elif user_email:
            # البحث عن user_id بناءً على البريد الإلكتروني
            conn_temp = get_db_connection()
            cur_temp = conn_temp.cursor()
            cur_temp.execute("SELECT id FROM users WHERE email = %s", (user_email,))
            user_row = cur_temp.fetchone()
            if user_row:
                actual_user_id = user_row['id']
            cur_temp.close()
            conn_temp.close()
        
        # Insert into database
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT INTO support_tickets 
            (ticket_number, user_id, user_email, full_name, phone, email, subject, description, attachment_url, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending')
            RETURNING id, ticket_number, created_at
        """, (ticket_number, actual_user_id, user_email, full_name, phone, email, subject, description, attachment_url))
        
        ticket = cursor.fetchone()
        conn.commit()
        cursor.close()
        conn.close()
        
        # Send confirmation email (optional)
        try:
            send_ticket_confirmation(email, full_name, ticket_number)
        except Exception as e:
            print(f"❌ خطأ في إرسال بريد التأكيد: {e}")
        
        return jsonify({
            'success': True,
            'message': 'تم إنشاء التذكرة بنجاح',
            'ticket_number': ticket_number,
            'ticket_id': ticket['id'],
            'created_at': ticket['created_at'].isoformat()
        })
        
    except Exception as e:
        print(f"❌ خطأ في إنشاء تذكرة الدعم: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/support/tickets', methods=['GET'])
def get_support_tickets():
    """جلب تذاكر المستخدم"""
    try:
        user_id = request.args.get('user_id')
        email = request.args.get('email')
        
        if not user_id and not email:
            return jsonify({
                'success': False,
                'error': 'user_id أو البريد الإلكتروني مطلوب'
            }), 400
        
        conn = get_db_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # البحث بـ user_id أولاً (الأكثر دقة)، ثم بالبريد الإلكتروني كبديل
        if user_id:
            cursor.execute("""
                SELECT 
                    id, ticket_number, subject, description, status, 
                    admin_response, created_at, updated_at, resolved_at
                FROM support_tickets
                WHERE user_id = %s
                ORDER BY created_at DESC
            """, (int(user_id),))
        else:
            cursor.execute("""
                SELECT 
                    id, ticket_number, subject, description, status, 
                    admin_response, created_at, updated_at, resolved_at
                FROM support_tickets
                WHERE email = %s OR user_email = %s
                ORDER BY created_at DESC
            """, (email, email))
        
        tickets = cursor.fetchall()
        cursor.close()
        conn.close()
        
        # Convert to JSON-serializable format
        tickets_list = []
        for ticket in tickets:
            tickets_list.append({
                'id': ticket['id'],
                'ticket_number': ticket['ticket_number'],
                'subject': ticket['subject'],
                'description': ticket['description'],
                'status': ticket['status'],
                'admin_response': ticket['admin_response'],
                'created_at': ticket['created_at'].isoformat() if ticket['created_at'] else None,
                'updated_at': ticket['updated_at'].isoformat() if ticket['updated_at'] else None,
                'resolved_at': ticket['resolved_at'].isoformat() if ticket['resolved_at'] else None
            })
        
        return jsonify({
            'success': True,
            'tickets': tickets_list
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب التذاكر: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/support/ticket/<ticket_number>', methods=['GET'])
def get_ticket_details(ticket_number):
    """جلب تفاصيل تذكرة محددة"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # Get ticket with user level
        cursor.execute("""
            SELECT st.*, u.loyalty_tier as user_level
            FROM support_tickets st
            LEFT JOIN users u ON st.user_id = u.id
            WHERE st.ticket_number = %s
        """, (ticket_number,))
        
        ticket = cursor.fetchone()
        
        if not ticket:
            return jsonify({
                'success': False,
                'error': 'التذكرة غير موجودة'
            }), 404
        
        # Get replies
        cursor.execute("""
            SELECT * FROM support_replies
            WHERE ticket_id = %s
            ORDER BY created_at ASC
        """, (ticket['id'],))
        
        replies = cursor.fetchall()
        cursor.close()
        conn.close()
        
        # Format response
        ticket_data = dict(ticket)
        ticket_data['created_at'] = ticket_data['created_at'].isoformat() if ticket_data['created_at'] else None
        ticket_data['updated_at'] = ticket_data['updated_at'].isoformat() if ticket_data['updated_at'] else None
        ticket_data['resolved_at'] = ticket_data['resolved_at'].isoformat() if ticket_data['resolved_at'] else None
        
        replies_list = []
        for reply in replies:
            replies_list.append({
                'id': reply['id'],
                'sender_type': reply['sender_type'],
                'sender_name': reply['sender_name'],
                'message': reply['message'],
                'created_at': reply['created_at'].isoformat() if reply['created_at'] else None
            })
        
        return jsonify({
            'success': True,
            'ticket': ticket_data,
            'replies': replies_list
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب تفاصيل التذكرة: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


def send_ticket_confirmation(email, full_name, ticket_number):
    """إرسال بريد تأكيد التذكرة"""
    try:
        sendgrid_key = os.environ.get('SENDGRID_API_KEY')
        if not sendgrid_key:
            print("⚠️ SENDGRID_API_KEY غير موجود")
            return
        
        message = Mail(
            from_email='support@rogerburger.com',
            to_emails=email,
            subject=f'تأكيد استلام تذكرة الدعم - {ticket_number}',
            html_content=f"""
            <div style="direction: rtl; text-align: right; font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
                <div style="background: linear-gradient(135deg, #ff6b35, #f7931e); padding: 20px; border-radius: 10px; text-align: center;">
                    <h1 style="color: white; margin: 0;">🎫 تذكرة دعم جديدة</h1>
                </div>
                
                <div style="background: #f9fafb; padding: 20px; border-radius: 10px; margin-top: 20px;">
                    <h2 style="color: #333;">مرحباً {full_name}،</h2>
                    <p style="color: #666; line-height: 1.6;">
                        شكراً لتواصلك مع فريق الدعم الفني لدينا. تم استلام تذكرتك بنجاح.
                    </p>
                    
                    <div style="background: white; padding: 15px; border-radius: 8px; margin: 20px 0; border-right: 4px solid #ff6b35;">
                        <p style="margin: 5px 0; color: #333;"><strong>رقم التذكرة:</strong> {ticket_number}</p>
                        <p style="margin: 5px 0; color: #666;">سيتم الرد على تذكرتك خلال 24 ساعة</p>
                    </div>
                    
                    <p style="color: #666; line-height: 1.6;">
                        يمكنك متابعة حالة تذكرتك من خلال صفحة "تذاكري" في الموقع.
                    </p>
                    
                    <p style="color: #999; font-size: 14px; margin-top: 30px;">
                        مع تحيات،<br>
                        فريق Roger Burger
                    </p>
                </div>
            </div>
            """
        )
        
        sg = SendGridAPIClient(sendgrid_key)
        response = sg.send(message)
        print(f"✅ تم إرسال بريد التأكيد إلى {email}")
        
    except Exception as e:
        print(f"❌ خطأ في إرسال بريد التأكيد: {e}")


# ==================== Admin Support APIs ====================

@app.route('/admin/support')
def admin_support_page():
    """صفحة إدارة تذاكر الدعم"""
    return render_template('admin_support.html')


@app.route('/uploads/<filename>')
def uploaded_file(filename):
    """عرض الملفات المرفوعة"""
    uploads_dir = os.path.join(os.getcwd(), 'uploads')
    return send_from_directory(uploads_dir, filename)


@app.route('/api/admin/support/tickets', methods=['GET'])
def get_all_support_tickets():
    """جلب جميع تذاكر الدعم (للإدارة فقط)"""
    try:
        # TODO: إضافة التحقق من صلاحيات الإدارة
        # auth_token = request.headers.get('Authorization')
        
        conn = get_db_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        cursor.execute("""
            SELECT 
                st.id, st.ticket_number, st.user_id, st.user_email, st.full_name, 
                st.phone, st.email, st.subject, st.description, st.attachment_url, 
                st.status, st.priority, st.admin_response, st.created_at, 
                st.updated_at, st.resolved_at,
                u.loyalty_tier as user_level
            FROM support_tickets st
            LEFT JOIN users u ON st.user_id = u.id
            ORDER BY 
                CASE 
                    WHEN st.status = 'pending' THEN 1
                    WHEN st.status = 'in-progress' THEN 2
                    WHEN st.status = 'resolved' THEN 3
                    WHEN st.status = 'closed' THEN 4
                END,
                st.created_at DESC
        """)
        
        tickets = cursor.fetchall()
        cursor.close()
        conn.close()
        
        # تحويل إلى JSON-serializable format
        tickets_list = []
        for ticket in tickets:
            tickets_list.append({
                'id': ticket['id'],
                'ticket_number': ticket['ticket_number'],
                'user_id': ticket['user_id'],
                'user_level': ticket.get('user_level'),
                'user_email': ticket['user_email'],
                'full_name': ticket['full_name'],
                'phone': ticket['phone'],
                'email': ticket['email'],
                'subject': ticket['subject'],
                'description': ticket['description'],
                'attachment_url': ticket['attachment_url'],
                'status': ticket['status'],
                'priority': ticket['priority'],
                'admin_response': ticket['admin_response'],
                'created_at': ticket['created_at'].isoformat() if ticket['created_at'] else None,
                'updated_at': ticket['updated_at'].isoformat() if ticket['updated_at'] else None,
                'resolved_at': ticket['resolved_at'].isoformat() if ticket['resolved_at'] else None
            })
        
        return jsonify({
            'success': True,
            'tickets': tickets_list,
            'total': len(tickets_list)
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب جميع التذاكر: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/admin/support/reply/<ticket_number>', methods=['POST'])
def admin_reply_to_ticket(ticket_number):
    """رد الإدارة على تذكرة"""
    try:
        # TODO: إضافة التحقق من صلاحيات الإدارة
        
        data = request.get_json()
        status = data.get('status')
        message = data.get('message')
        sender_name = data.get('sender_name', 'الإدارة')
        
        if not status or not message:
            return jsonify({
                'success': False,
                'error': 'الحالة والرسالة مطلوبة'
            }), 400
        
        conn = get_db_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # تحديث حالة التذكرة
        cursor.execute("""
            UPDATE support_tickets
            SET status = %s,
                admin_response = %s,
                updated_at = CURRENT_TIMESTAMP,
                resolved_at = CASE WHEN %s IN ('resolved', 'closed') THEN CURRENT_TIMESTAMP ELSE resolved_at END
            WHERE ticket_number = %s
            RETURNING id, email, full_name
        """, (status, message, status, ticket_number))
        
        ticket = cursor.fetchone()
        
        if not ticket:
            cursor.close()
            conn.close()
            return jsonify({
                'success': False,
                'error': 'التذكرة غير موجودة'
            }), 404
        
        # إضافة الرد في جدول الردود
        cursor.execute("""
            INSERT INTO support_replies (ticket_id, sender_type, sender_name, message)
            VALUES (%s, 'admin', %s, %s)
            RETURNING id, created_at
        """, (ticket['id'], sender_name, message))
        
        reply = cursor.fetchone()
        conn.commit()
        cursor.close()
        conn.close()
        
        # إرسال بريد إلكتروني للعميل (اختياري)
        try:
            send_reply_notification(ticket['email'], ticket['full_name'], ticket_number, message)
        except Exception as e:
            print(f"⚠️ فشل إرسال بريد الإشعار: {e}")
        
        return jsonify({
            'success': True,
            'message': 'تم إرسال الرد وتحديث الحالة بنجاح',
            'reply_id': reply['id'],
            'created_at': reply['created_at'].isoformat()
        })
        
    except Exception as e:
        print(f"❌ خطأ في الرد على التذكرة: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/admin/support/update-status/<ticket_number>', methods=['PUT'])
def update_ticket_status(ticket_number):
    """تحديث حالة التذكرة فقط"""
    try:
        data = request.get_json()
        status = data.get('status')
        
        if not status:
            return jsonify({
                'success': False,
                'error': 'الحالة مطلوبة'
            }), 400
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute("""
            UPDATE support_tickets
            SET status = %s,
                updated_at = CURRENT_TIMESTAMP,
                resolved_at = CASE WHEN %s IN ('resolved', 'closed') THEN CURRENT_TIMESTAMP ELSE resolved_at END
            WHERE ticket_number = %s
        """, (status, status, ticket_number))
        
        conn.commit()
        cursor.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم تحديث حالة التذكرة بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في تحديث حالة التذكرة: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/admin/support/update-priority/<ticket_number>', methods=['PUT'])
def update_ticket_priority(ticket_number):
    """تحديث أولوية التذكرة"""
    try:
        data = request.get_json()
        priority = data.get('priority', 'normal')
        
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute("""
            UPDATE support_tickets
            SET priority = %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE ticket_number = %s
        """, (priority, ticket_number))
        
        conn.commit()
        cursor.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'تم تحديث أولوية التذكرة بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في تحديث أولوية التذكرة: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


def send_reply_notification(email, full_name, ticket_number, reply_message):
    """إرسال إشعار برد الإدارة"""
    try:
        sendgrid_key = os.environ.get('SENDGRID_API_KEY')
        if not sendgrid_key:
            print("⚠️ SENDGRID_API_KEY غير موجود")
            return
        
        message = Mail(
            from_email='support@rogerburger.com',
            to_emails=email,
            subject=f'رد جديد على تذكرة الدعم - {ticket_number}',
            html_content=f"""
            <div style="direction: rtl; text-align: right; font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
                <div style="background: linear-gradient(135deg, #ff6b35, #f7931e); padding: 20px; border-radius: 10px; text-align: center;">
                    <h1 style="color: white; margin: 0;">💬 رد جديد على تذكرتك</h1>
                </div>
                
                <div style="background: #f9fafb; padding: 20px; border-radius: 10px; margin-top: 20px;">
                    <h2 style="color: #333;">مرحباً {full_name}،</h2>
                    <p style="color: #666; line-height: 1.6;">
                        تم الرد على تذكرة الدعم الخاصة بك: <strong>{ticket_number}</strong>
                    </p>
                    
                    <div style="background: white; padding: 15px; border-radius: 8px; margin: 20px 0; border-right: 4px solid #ff6b35;">
                        <p style="margin: 5px 0; color: #666; line-height: 1.8;">{reply_message}</p>
                    </div>
                    
                    <p style="color: #666; line-height: 1.6;">
                        يمكنك متابعة تذكرتك والرد عليها من خلال الموقع.
                    </p>
                    
                    <p style="color: #999; font-size: 14px; margin-top: 30px;">
                        مع تحيات،<br>
                        فريق Roger Burger
                    </p>
                </div>
            </div>
            """
        )
        
        sg = SendGridAPIClient(sendgrid_key)
        response = sg.send(message)
        print(f"✅ تم إرسال إشعار الرد إلى {email}")
        
    except Exception as e:
        print(f"❌ خطأ في إرسال إشعار الرد: {e}")


# ================ إدارة النقاط API ================

@app.route('/api/admin/users', methods=['GET'])
def get_admin_users():
    """جلب جميع المستخدمين للإدارة"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        cursor.execute("""
            SELECT id, full_name, email, phone, points, loyalty_tier, total_spent, created_at
            FROM users 
            ORDER BY created_at DESC
        """)
        
        users = cursor.fetchall()
        cursor.close()
        conn.close()
        
        # تحويل إلى قائمة JSON-serializable
        users_list = []
        for user in users:
            users_list.append({
                'id': user['id'],
                'full_name': user['full_name'],
                'email': user['email'],
                'phone': user['phone'],
                'points': user['points'] or 0,
                'loyalty_tier': user['loyalty_tier'] or 'برونزي',
                'total_spent': float(user['total_spent']) if user['total_spent'] else 0.0,
                'created_at': user['created_at'].isoformat() if user['created_at'] else None
            })
        
        return jsonify({
            'success': True,
            'users': users_list
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب المستخدمين: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@app.route('/api/admin/points/update', methods=['POST'])
def update_user_points():
    """تحديث نقاط المستخدم"""
    try:
        data = request.get_json()
        user_id = data.get('user_id')
        action = data.get('action')  # 'add' or 'subtract'
        amount = int(data.get('amount'))
        reason = data.get('reason')
        
        if not all([user_id, action, amount, reason]):
            return jsonify({
                'success': False,
                'error': 'جميع الحقول مطلوبة'
            }), 400
        
        conn = get_db_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب النقاط الحالية
        cursor.execute("SELECT points FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()
        
        if not user:
            return jsonify({
                'success': False,
                'error': 'المستخدم غير موجود'
            }), 404
        
        current_points = user['points'] or 0
        
        # حساب النقاط الجديدة
        if action == 'add':
            new_points = current_points + amount
        elif action == 'subtract':
            new_points = max(0, current_points - amount)  # لا تسمح بالنقاط السالبة
        else:
            return jsonify({
                'success': False,
                'error': 'نوع العملية غير صحيح'
            }), 400
        
        # حساب المستوى الجديد بناءً على النقاط
        new_tier = calculate_loyalty_tier(new_points)
        
        # تحديث النقاط والمستوى
        cursor.execute("""
            UPDATE users 
            SET points = %s, loyalty_tier = %s 
            WHERE id = %s
        """, (new_points, new_tier, user_id))
        
        # إضافة سجل في تاريخ النقاط (إذا كان الجدول موجود)
        try:
            cursor.execute("""
                INSERT INTO points_history (user_id, change_amount, reason, admin_action, created_at)
                VALUES (%s, %s, %s, %s, NOW())
            """, (user_id, amount if action == 'add' else -amount, reason, True))
        except:
            pass  # إذا لم يكن جدول التاريخ موجود
        
        conn.commit()
        cursor.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': f'تم {action} {amount} نقطة بنجاح',
            'new_points': new_points,
            'new_tier': new_tier
        })
        
    except Exception as e:
        print(f"❌ خطأ في تحديث النقاط: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@app.route('/api/admin/statistics', methods=['GET'])
def get_admin_statistics():
    """جلب إحصائيات النظام"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # إجمالي المستخدمين
        cursor.execute("SELECT COUNT(*) FROM users")
        total_users = cursor.fetchone()[0]
        
        # إجمالي النقاط
        cursor.execute("SELECT COALESCE(SUM(points), 0) FROM users")
        total_points = cursor.fetchone()[0]
        
        # إجمالي المبلغ المنفق
        cursor.execute("SELECT COALESCE(SUM(total_spent), 0) FROM users")
        total_spent = cursor.fetchone()[0]
        
        cursor.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'total_users': total_users,
            'total_points': total_points,
            'total_spent': float(total_spent)
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب الإحصائيات: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# ================================
# Points Management API
# ================================

@app.route('/admin/points')
def points_admin_page():
    """صفحة إدارة النقاط"""
    return render_template('points_admin.html')


@app.route('/api/admin/users', methods=['GET'])
def get_all_users():
    """جلب جميع المستخدمين مع نقاطهم"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        cursor.execute("""
            SELECT id, full_name, email, phone, points, loyalty_tier, total_spent
            FROM users 
            ORDER BY points DESC
        """)
        
        users = cursor.fetchall()
        cursor.close()
        conn.close()
        
        users_list = []
        for user in users:
            users_list.append({
                'id': user['id'],
                'full_name': user['full_name'],
                'email': user['email'],
                'phone': user['phone'],
                'points': user['points'] or 0,
                'loyalty_tier': user['loyalty_tier'] or 'برونزي',
                'total_spent': float(user['total_spent']) if user['total_spent'] else 0.0
            })
        
        return jsonify({
            'success': True,
            'users': users_list
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب المستخدمين: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/admin/statistics', methods=['GET'])
def get_admin_statistics():
    """جلب إحصائيات النظام"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # إجمالي المستخدمين
        cursor.execute("SELECT COUNT(*) as total FROM users")
        total_users = cursor.fetchone()['total']
        
        # إجمالي النقاط
        cursor.execute("SELECT COALESCE(SUM(points), 0) as total FROM users")
        total_points = cursor.fetchone()['total']
        
        cursor.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'total_users': total_users,
            'total_points': total_points
        })
        
    except Exception as e:
        print(f"❌ خطأ في جلب الإحصائيات: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/admin/points/update', methods=['POST'])
def update_user_points():
    """تحديث نقاط المستخدم"""
    try:
        data = request.get_json()
        user_id = data.get('user_id')
        action = data.get('action')  # 'add' or 'subtract'
        amount = int(data.get('amount'))
        reason = data.get('reason')
        
        if not all([user_id, action, amount, reason]):
            return jsonify({
                'success': False,
                'error': 'جميع الحقول مطلوبة'
            }), 400
        
        conn = get_db_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # جلب النقاط الحالية
        cursor.execute("SELECT points FROM users WHERE id = %s", (user_id,))
        user = cursor.fetchone()
        
        if not user:
            return jsonify({
                'success': False,
                'error': 'المستخدم غير موجود'
            }), 404
        
        current_points = user['points'] or 0
        
        # حساب النقاط الجديدة
        if action == 'add':
            new_points = current_points + amount
        elif action == 'subtract':
            new_points = max(0, current_points - amount)  # منع النقاط السالبة
        else:
            return jsonify({
                'success': False,
                'error': 'عملية غير صحيحة'
            }), 400
        
        # حساب المستوى الجديد
        def calculate_loyalty_tier(points):
            if points >= 450000:
                return 'نخبة'
            elif points >= 200000:
                return 'ماسي'
            elif points >= 80000:
                return 'بلاتيني'
            elif points >= 20000:
                return 'ذهبي'
            elif points >= 5000:
                return 'فضي'
            else:
                return 'برونزي'
        
        new_tier = calculate_loyalty_tier(new_points)
        
        # تحديث النقاط والمستوى
        cursor.execute("""
            UPDATE users 
            SET points = %s, loyalty_tier = %s 
            WHERE id = %s
        """, (new_points, new_tier, user_id))
        
        # تسجيل العملية في سجل النقاط (إذا كان الجدول موجود)
        try:
            cursor.execute("""
                INSERT INTO point_transactions 
                (user_id, transaction_type, points, description, created_at)
                VALUES (%s, %s, %s, %s, NOW())
            """, (user_id, action, amount, reason))
        except:
            pass  # الجدول غير موجود، تجاهل
        
        conn.commit()
        cursor.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'new_points': new_points,
            'new_tier': new_tier,
            'message': f'تم {action} {amount} نقطة بنجاح'
        })
        
    except Exception as e:
        print(f"❌ خطأ في تحديث النقاط: {e}")
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


# تهيئة قاعدة البيانات عند بدء التطبيق (يعمل مع Gunicorn و Flask)
print("🔧 تهيئة قاعدة البيانات عند بدء التطبيق...")
init_db()
print("✅ اكتملت تهيئة قاعدة البيانات")

if __name__ == '__main__':
    print("🚀 خادم Roger Burger Loyalty يعمل...")
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=True)

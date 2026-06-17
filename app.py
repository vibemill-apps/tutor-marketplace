import os
import uuid
from datetime import datetime

from dotenv import load_dotenv
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    send_from_directory,
)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.utils import secure_filename

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-key-change-me")
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///tutorconnect.db"
app.config["UPLOAD_FOLDER"] = os.path.join(app.root_path, "static", "uploads")
app.config["ALLOWED_EXTENSIONS"] = {"png", "jpg", "jpeg", "gif"}

os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

db = SQLAlchemy(app)

# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    tokens = db.Column(db.Integer, default=100)
    is_verified_tutor = db.Column(db.Boolean, default=False)
    listings = db.relationship("Listing", backref="poster", lazy=True)
    bids = db.relationship("Bid", backref="tutor", lazy=True)


class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    listings = db.relationship("Listing", backref="category", lazy=True)


class Listing(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    subject = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=True)
    rate = db.Column(db.String(50), nullable=False)  # e.g. "$30/hr" or "30 Tokens"
    location = db.Column(db.String(200), nullable=True)
    time_info = db.Column(db.String(200), nullable=True)
    image_file = db.Column(db.String(300), nullable=True)
    category_id = db.Column(db.Integer, db.ForeignKey("category.id"), nullable=True)
    poster_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    status = db.Column(db.String(20), default="open")  # open / completed
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    bids = db.relationship("Bid", backref="listing", lazy=True, cascade="all, delete-orphan")


class Bid(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    listing_id = db.Column(db.Integer, db.ForeignKey("listing.id"), nullable=False)
    tutor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    amount = db.Column(db.Integer, nullable=False)  # in Tokens
    message = db.Column(db.Text, nullable=True)
    accepted = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def allowed_file(filename):
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower() in app.config["ALLOWED_EXTENSIONS"]
    )


def get_current_user():
    username = session.get("username")
    if not username:
        return None
    return User.query.filter_by(username=username).first()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    category_filter = request.args.get("category")
    query = Listing.query.filter_by(status="open")
    if category_filter:
        query = query.filter_by(category_id=int(category_filter))
    listings = query.order_by(Listing.created_at.desc()).all()
    categories = Category.query.all()
    user = get_current_user()
    return render_template(
        "index.html",
        listings=listings,
        categories=categories,
        selected_category=category_filter,
        user=user,
    )


@app.route("/items/<int:listing_id>")
def listing_detail(listing_id):
    listing = Listing.query.get_or_404(listing_id)
    user = get_current_user()
    bids = Bid.query.filter_by(listing_id=listing_id).order_by(Bid.created_at.desc()).all()
    return render_template(
        "listing_detail.html", listing=listing, bids=bids, user=user
    )


@app.route("/post", methods=["GET", "POST"])
def post_listing():
    user = get_current_user()
    if not user:
        flash("You must log in first.")
        return redirect(url_for("login"))

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        subject = request.form.get("subject", "").strip()
        description = request.form.get("description", "").strip()
        rate = request.form.get("rate", "").strip()
        location = request.form.get("location", "").strip()
        time_info = request.form.get("time_info", "").strip()
        category_id = request.form.get("category_id", type=int)

        if not title or not subject or not rate:
            flash("Title, subject, and rate are required.")
            return render_template("post.html", user=user, categories=Category.query.all())

        # handle image upload
        image_file = None
        if "image" in request.files:
            file = request.files["image"]
            if file and file.filename and allowed_file(file.filename):
                ext = file.filename.rsplit(".", 1)[1].lower()
                safe_name = f"{uuid.uuid4().hex}.{ext}"
                file.save(os.path.join(app.config["UPLOAD_FOLDER"], safe_name))
                image_file = safe_name

        listing = Listing(
            title=title,
            subject=subject,
            description=description,
            rate=rate,
            location=location,
            time_info=time_info,
            image_file=image_file,
            category_id=category_id,
            poster_id=user.id,
            status="open",
        )
        db.session.add(listing)
        db.session.commit()
        flash("Listing posted!")
        return redirect(url_for("index"))

    categories = Category.query.all()
    return render_template("post.html", user=user, categories=categories)


@app.route("/bid/<int:listing_id>", methods=["POST"])
def place_bid(listing_id):
    user = get_current_user()
    if not user:
        flash("Log in to bid.")
        return redirect(url_for("login"))

    listing = Listing.query.get_or_404(listing_id)
    if listing.status != "open":
        flash("This listing is no longer open.")
        return redirect(url_for("listing_detail", listing_id=listing_id))

    amount = request.form.get("amount", type=int)
    message = request.form.get("message", "").strip()

    if not amount or amount < 1:
        flash("Enter a valid bid amount (at least 1 Token).")
        return redirect(url_for("listing_detail", listing_id=listing_id))

    if user.tokens < amount:
        flash("You don't have enough Tokens.")
        return redirect(url_for("listing_detail", listing_id=listing_id))

    bid = Bid(listing_id=listing_id, tutor_id=user.id, amount=amount, message=message)
    db.session.add(bid)
    db.session.commit()
    flash("Bid placed!")
    return redirect(url_for("listing_detail", listing_id=listing_id))


@app.route("/accept_bid/<int:bid_id>", methods=["POST"])
def accept_bid(bid_id):
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))

    bid = Bid.query.get_or_404(bid_id)
    listing = bid.listing

    if listing.poster_id != user.id:
        flash("Only the listing poster can accept bids.")
        return redirect(url_for("listing_detail", listing_id=listing.id))

    if listing.status != "open":
        flash("Listing is no longer open.")
        return redirect(url_for("listing_detail", listing_id=listing.id))

    # Transfer tokens from tutor to poster
    tutor = User.query.get(bid.tutor_id)
    if tutor.tokens < bid.amount:
        flash("Tutor doesn't have enough Tokens anymore.")
        return redirect(url_for("listing_detail", listing_id=listing.id))

    tutor.tokens -= bid.amount
    user.tokens += bid.amount

    bid.accepted = True
    listing.status = "completed"
    db.session.commit()
    flash(f"Accepted bid from {tutor.username}! Tokens transferred.")
    return redirect(url_for("listing_detail", listing_id=listing.id))


@app.route("/mark_sold/<int:listing_id>", methods=["POST"])
def mark_sold(listing_id):
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))

    listing = Listing.query.get_or_404(listing_id)
    if listing.poster_id != user.id:
        flash("Only the poster can mark sold.")
        return redirect(url_for("listing_detail", listing_id=listing_id))

    listing.status = "completed"
    db.session.commit()
    flash("Marked as completed.")
    return redirect(url_for("listing_detail", listing_id=listing_id))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        role = request.form.get("role", "student")  # student or tutor

        if not username:
            flash("Username is required.")
            return render_template("login.html")

        user = User.query.filter_by(username=username).first()
        if not user:
            user = User(username=username, tokens=100, is_verified_tutor=(role == "tutor"))
            db.session.add(user)
            db.session.commit()

        session["username"] = user.username
        flash(f"Logged in as {user.username}")
        return redirect(url_for("index"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.pop("username", None)
    flash("Logged out.")
    return redirect(url_for("index"))


@app.route("/profile")
def profile():
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))
    return render_template("profile.html", user=user)


@app.route("/verify", methods=["POST"])
def verify_tutor():
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))

    if "transcript" not in request.files:
        flash("No file uploaded.")
        return redirect(url_for("profile"))

    file = request.files["transcript"]
    if file and file.filename and allowed_file(file.filename):
        ext = file.filename.rsplit(".", 1)[1].lower()
        safe_name = f"transcript_{user.id}_{uuid.uuid4().hex}.{ext}"
        file.save(os.path.join(app.config["UPLOAD_FOLDER"], safe_name))
        user.is_verified_tutor = True
        db.session.commit()
        flash("You are now a verified tutor!")
    else:
        flash("Please upload a PNG or JPG file.")

    return redirect(url_for("profile"))


@app.route("/uploads/<filename>")
def uploaded_file(filename):
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename)


# ---------------------------------------------------------------------------
# Seed data
# ---------------------------------------------------------------------------

def seed_data():
    if Category.query.first() is not None:
        return

    categories = [
        "Math",
        "Science",
        "Languages",
        "Humanities",
        "Test Prep",
        "Computer Science",
        "Music",
        "Other",
    ]
    for name in categories:
        db.session.add(Category(name=name))
    db.session.commit()

    # create a demo tutor user
    tutor = User(username="alex_tutor", tokens=500, is_verified_tutor=True)
    student = User(username="sam_student", tokens=200)
    db.session.add_all([tutor, student])
    db.session.commit()

    cat_math = Category.query.filter_by(name="Math").first()
    cat_sci = Category.query.filter_by(name="Science").first()
    cat_lang = Category.query.filter_by(name="Languages").first()

    listings = [
        Listing(
            title="Calculus II exam prep — need help with series",
            subject="Calculus II",
            description="I'm struggling with Taylor series and convergence tests. Looking for someone who can explain clearly. Prefer in-person at the library.",
            rate="35 Tokens/hr",
            location="Main Library, 3rd floor",
            time_info="Tuesday 7pm or Thursday 6pm",
            category_id=cat_math.id,
            poster_id=student.id,
            status="open",
        ),
        Listing(
            title="Organic Chemistry mechanisms tutor needed",
            subject="Organic Chemistry",
            description="Need a peer who has taken O-Chem II. I'm stuck on SN1/SN2/E1/E2 mechanisms. Ideally meet twice this week.",
            rate="40 Tokens/hr",
            location="Science Building Room 201",
            time_info="Wednesday 3pm-5pm, Friday 2pm-4pm",
            category_id=cat_sci.id,
            poster_id=student.id,
            status="open",
        ),
        Listing(
            title="Spanish conversation practice — intermediate level",
            subject="Spanish",
            description="I'm preparing for a study abroad in Spain. Want to practice conversational Spanish for 1 hour, twice a week. Native or fluent speakers preferred.",
            rate="25 Tokens/hr",
            location="Coffee shop on campus",
            time_info="Flexible – evenings work best",
            category_id=cat_lang.id,
            poster_id=student.id,
            status="open",
        ),
    ]
    db.session.add_all(listings)
    db.session.commit()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

with app.app_context():
    db.create_all()
    seed_data()

if __name__ == "__main__":
    app.run(debug=True)
# not sure why

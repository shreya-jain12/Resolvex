from flask import Flask, render_template
import os

app = Flask(__name__, template_folder='templates')
print("Flask template search folder:", app.template_folder)


@app.route('/')
def home():
    print("Current working directory:", os.getcwd())
    print("Templates folder exists:", os.path.exists('templates/customer/new_ticket.html'))
    print("Templates folder absolute path:", os.path.abspath('templates/customer/new_ticket.html'))
    return render_template('templates/customer/new_ticket.html')

if __name__ == '__main__':
    app.run(debug=True)

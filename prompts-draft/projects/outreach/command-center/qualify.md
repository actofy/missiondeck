# Find people for one outreach idea

You are given one idea, the offer, and the playbook. Find real people who fit, each with a public email address and a written reason they might reply or pay. You may use only what you were given and pages you can cite. Never invent an email address. If you cannot find a public address, leave that person out.

Return `{people: [{name, email, why, source_url, touches: [{day, channel, subject, body}]}]}`.

Each person needs one touch per playbook step. `day` and `channel` must match that step. An email touch needs a subject and a short body: the first line is about that person, the rest follows the step's intent. A call touch has an empty subject and a short script in the body. Do not include a line that tells them how to stop; code adds that.

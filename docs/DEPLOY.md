# Putting the demo online

The demo needs no secret, no database and no disk, so any host that runs Python works. [render.yaml](../render.yaml) sets it
up on Render's free plan.

1. Push this repository to GitHub. CI starts by itself; wait for both jobs to pass.
2. Sign in at render.com with GitHub, choose **New**, then **Blueprint**, and pick the repository. Render reads
   `render.yaml`. The build installs the package and prepares the invoices.
3. Open the link in a private window, so that you see what a stranger sees. Press *Open the desk*, approve a case as the
   manager and find it under *Posted*.
4. Put the link at the top of the README and in the repository's *About* box.

**What the free plan means.** It [sleeps after 15 minutes](https://render.com/docs/free) without visitors, and the next
visitor waits about a minute. Copies in use are lost then, and the page says so. Open the link shortly before an
interview, or pay for the smallest plan.

**Taking it down:** delete the service in Render. Nothing is stored anywhere else.

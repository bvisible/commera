/* commera-plugin-api: 1 */
const n = {
  sidebar: [
    {
      name: "open",
      label: "Helpdesk",
      requires: "HD Ticket",
      run: ({ openUrl: e }) => e("/helpdesk")
    }
  ]
};
export {
  n as default
};
